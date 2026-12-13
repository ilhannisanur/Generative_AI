"""The tool loop that drives every agent role. See ARCHITECTURE § Claude API usage.

One call to `run_agent()` is one agent step: it streams turns from Claude, runs the tools the
agent calls, and returns the deliverable the agent hands in through its submit tool.
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

import anthropic
from anthropic import transform_schema
from anthropic.types.beta import (
    BetaMessage,
    BetaMessageParam,
    BetaTextBlockParam,
    BetaToolParam,
    BetaToolResultBlockParam,
    BetaToolUseBlock,
)
from pydantic import BaseModel, ConfigDict, ValidationError

from app.agents.roles import ASK_USER_TOOL, Role
from app.llm.client import FALLBACK_BETA, MODEL
from app.llm.cost import RunCost, message_token_counts, tokens_cost
from app.llm.errors import AgentError
from app.schemas.artifacts import Design, Review, Spec, TaskResult, TestReport
from app.schemas.events import (
    AgentRef,
    AgentRole,
    AgentTextDelta,
    DesignSubmitted,
    EventPayload,
    ReviewSubmitted,
    SpecSubmitted,
    TaskResultSubmitted,
    TestReportSubmitted,
    ToolCall,
    ToolResult,
    Usage,
)
from app.schemas.run import Answer, ClarifyingQuestion

logger = logging.getLogger(__name__)

MAX_TOKENS = 64_000
# Text deltas are batched so the UI gets a steady stream instead of one event per token.
TEXT_FLUSH_SECONDS = 0.1
# Re-requests of one turn after the SDK could not parse a streamed tool input at all.
MAX_UNREADABLE_TOOL_INPUT_RETRIES = 2
MAX_QUESTIONS = 3

ROLE_NAMES: dict[AgentRole, str] = {
    "pm": "product manager",
    "architect": "architect",
    "engineer": "engineer",
    "qa": "QA engineer",
    "reviewer": "reviewer",
}

SUBMIT_REMINDER = (
    "You ended your turn without handing in your work. Finish whatever is left, then call "
    "{submit_tool}. Your work only counts once {submit_tool} accepts it."
)


@dataclass(frozen=True)
class ToolOutput:
    """What a workspace tool returns to the agent. `text` is already byte-capped."""

    text: str
    is_error: bool


# Runs one workspace tool. It validates the input against the tool's schema itself and
# returns a validation failure as an error ToolOutput. It raises only when the tool cannot
# run at all (for example the sandbox is gone), which fails the step.
RunTool = Callable[[str, dict[str, Any]], Awaitable[ToolOutput]]
Emit = Callable[[AgentRef, EventPayload], Awaitable[None]]
AskUser = Callable[[list[ClarifyingQuestion]], Awaitable[list[Answer]]]


class AskUserInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    questions: list[ClarifyingQuestion]


ASK_USER_DEFINITION: BetaToolParam = {
    "name": ASK_USER_TOOL,
    "description": (
        f"Ask the user up to {MAX_QUESTIONS} clarifying questions, all in one call, and wait "
        "for their answers. Use it only when the idea is ambiguous in a way that changes what "
        "gets built. Give each question a short unique id such as Q1."
    ),
    "input_schema": transform_schema(AskUserInput),
}


async def run_agent(
    role: Role,
    instance: int,
    user_message: str,
    *,
    client: anthropic.AsyncAnthropic,
    workspace_tools: Sequence[BetaToolParam],
    run_tool: RunTool,
    emit: Emit,
    cost: RunCost,
    ask_user: AskUser | None = None,
) -> BaseModel:
    """Run one agent step to its validated deliverable.

    `workspace_tools` are the definitions (name, description, input_schema) of the workspace
    tools in `role.tools`; this function makes them strict and streamed. Raises AgentError
    with a readable reason when the step cannot finish, including when the budget runs out.
    """
    if ASK_USER_TOOL in role.tools and ask_user is None:
        raise ValueError(f"role {role.name} uses {ASK_USER_TOOL} but no ask_user callback given")
    agent = AgentRef(role=role.name, instance=instance)
    name = ROLE_NAMES[role.name]
    tools = build_tools(role, workspace_tools)
    workspace_names = frozenset(tool["name"] for tool in workspace_tools)
    system: list[BetaTextBlockParam] = [
        {"type": "text", "text": role.system_prompt, "cache_control": {"type": "ephemeral"}}
    ]
    messages: list[BetaMessageParam] = [{"role": "user", "content": user_message}]
    reminders = 0

    while True:
        message = await _stream_turn(client, role, tools, system, messages, agent, emit)
        await _record_usage(message, agent, emit, cost)
        # The full content goes back unchanged, thinking blocks included.
        messages.append({"role": "assistant", "content": cast(Any, message.content)})

        if message.stop_reason == "refusal":
            raise AgentError(f"The AI service declined to continue the {name}'s work.")
        if message.stop_reason == "max_tokens":
            raise AgentError(f"The {name}'s reply got too long and was cut off.")
        tool_uses = [block for block in message.content if block.type == "tool_use"]
        if message.stop_reason == "end_turn" and not tool_uses:
            reminders += 1
            if reminders > 1:
                raise AgentError(f"The {name} stopped without handing in its work.")
            reminder = SUBMIT_REMINDER.format(submit_tool=role.submit_tool)
            messages.append({"role": "user", "content": reminder})
            continue
        if message.stop_reason != "tool_use":
            logger.error("unexpected stop_reason %s for %s", message.stop_reason, role.name)
            raise AgentError(f"The {name} stopped for an unexpected reason.")

        deliverable, results = await _handle_tool_uses(
            role, tool_uses, workspace_names, run_tool, ask_user, agent, emit
        )
        if deliverable is not None:
            await emit(agent, submitted_payload(deliverable))
            return deliverable
        # Every result of the turn goes back in one user message.
        messages.append({"role": "user", "content": results})


def build_tools(role: Role, workspace_tools: Sequence[BetaToolParam]) -> list[BetaToolParam]:
    """Strict, eagerly streamed tools in a fixed order: workspace tools, ask_user, submit."""
    expected = sorted(name for name in role.tools if name != ASK_USER_TOOL)
    given = sorted(tool["name"] for tool in workspace_tools)
    if given != expected:
        raise ValueError(f"role {role.name} needs workspace tools {expected}, got {given}")
    definitions: list[BetaToolParam] = list(workspace_tools)
    if ASK_USER_TOOL in role.tools:
        definitions.append(ASK_USER_DEFINITION)
    definitions.append(submit_tool_definition(role))
    return [{**tool, "strict": True, "eager_input_streaming": True} for tool in definitions]


def submit_tool_definition(role: Role) -> BetaToolParam:
    deliverable = role.deliverable.__name__
    return {
        "name": role.submit_tool,
        "description": (
            f"Hand in your finished {deliverable}. Call it once, on its own, when your work is "
            "complete. It ends your step; nothing you do after it counts."
        ),
        "input_schema": transform_schema(role.deliverable),
    }


def submitted_payload(deliverable: BaseModel) -> EventPayload:
    match deliverable:
        case Spec():
            return SpecSubmitted(type="spec_submitted", spec=deliverable)
        case Design():
            return DesignSubmitted(type="design_submitted", design=deliverable)
        case TaskResult():
            return TaskResultSubmitted(type="task_result_submitted", result=deliverable)
        case TestReport():
            return TestReportSubmitted(type="test_report_submitted", report=deliverable)
        case Review():
            return ReviewSubmitted(type="review_submitted", review=deliverable)
    raise TypeError(f"no submitted event for {type(deliverable).__name__}")


def validation_message(exc: ValidationError) -> str:
    """Readable list of what is wrong with a tool input, for the agent."""
    problems = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(part) for part in error["loc"]) or "input"
        problems.append(f"{location}: {error['msg']}")
    return "Invalid input. " + "; ".join(problems)


def validate_deliverable(role: Role, tool_input: object) -> BaseModel | str:
    """The deliverable, or a message telling the agent what to fix."""
    try:
        deliverable = role.deliverable.model_validate(tool_input)
    except ValidationError as exc:
        return validation_message(exc)
    if role.check_deliverable is not None:
        problem = role.check_deliverable(deliverable)
        if problem is not None:
            return problem
    return deliverable


def parse_questions(tool_input: object) -> list[ClarifyingQuestion] | str:
    """The questions, or a message telling the agent what to fix."""
    try:
        questions = AskUserInput.model_validate(tool_input).questions
    except ValidationError as exc:
        return validation_message(exc)
    if not 1 <= len(questions) <= MAX_QUESTIONS:
        return f"Ask between 1 and {MAX_QUESTIONS} questions in one call."
    ids = [question.id for question in questions]
    if len(set(ids)) != len(ids) or not all(ids):
        return "Give every question a unique, non-empty id."
    return questions


def format_answers(questions: list[ClarifyingQuestion], answers: list[Answer]) -> str:
    by_id = {answer.question_id: answer.text for answer in answers}
    return "\n\n".join(
        f"Q: {question.text}\nA: {by_id.get(question.id, '(no answer given)')}"
        for question in questions
    )


def tool_result_block(tool_use_id: str, output: ToolOutput) -> BetaToolResultBlockParam:
    return {
        "type": "tool_result",
        "tool_use_id": tool_use_id,
        "content": output.text,
        "is_error": output.is_error,
    }


async def _stream_turn(
    client: anthropic.AsyncAnthropic,
    role: Role,
    tools: list[BetaToolParam],
    system: list[BetaTextBlockParam],
    messages: list[BetaMessageParam],
    agent: AgentRef,
    emit: Emit,
) -> BetaMessage:
    name = ROLE_NAMES[role.name]
    unreadable = 0
    while True:
        try:
            return await _stream_once(client, role, tools, system, messages, agent, emit)
        except ValidationError:
            raise
        except ValueError:
            # The SDK could not parse a streamed tool input at all. It raised before the
            # tool_use block completed, so there is no tool_use_id to answer: re-issue the turn.
            unreadable += 1
            logger.warning("unreadable tool input from %s, retry %d", role.name, unreadable)
            if unreadable > MAX_UNREADABLE_TOOL_INPUT_RETRIES:
                raise AgentError(
                    f"The {name} kept sending tool input that could not be read."
                ) from None
        except anthropic.AuthenticationError as exc:
            raise AgentError(
                "The AI service rejected this server's credentials. Check the API key or "
                "sign-in on the server."
            ) from exc
        except anthropic.PermissionDeniedError as exc:
            raise AgentError("This server's AI account is not allowed to use the model.") from exc
        except anthropic.RateLimitError as exc:
            raise AgentError(
                "The AI service is rate limiting this server. Try again in a few minutes."
            ) from exc
        except anthropic.APIStatusError as exc:
            logger.error("Claude API error %s: %s", exc.status_code, exc.message)
            raise AgentError(
                f"The AI service returned an error while the {name} was working."
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise AgentError("This server could not reach the AI service.") from exc


async def _stream_once(
    client: anthropic.AsyncAnthropic,
    role: Role,
    tools: list[BetaToolParam],
    system: list[BetaTextBlockParam],
    messages: list[BetaMessageParam],
    agent: AgentRef,
    emit: Emit,
) -> BetaMessage:
    pending = ""
    last_flush = time.monotonic()
    async with client.beta.messages.stream(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        betas=[FALLBACK_BETA],
        fallbacks="default",
        output_config={"effort": role.effort},
        # Caches the growing conversation; the system prompt carries its own breakpoint
        # so the tools and prompt are shared across steps and runs.
        cache_control={"type": "ephemeral"},
        system=system,
        tools=tools,
        tool_choice={"type": "auto"},
        messages=messages,
    ) as stream:
        async for event in stream:
            if event.type != "text":
                continue
            pending += event.text
            now = time.monotonic()
            if now - last_flush >= TEXT_FLUSH_SECONDS:
                await emit(agent, AgentTextDelta(type="agent_text_delta", text=pending))
                pending = ""
                last_flush = now
        if pending:
            await emit(agent, AgentTextDelta(type="agent_text_delta", text=pending))
        return await stream.get_final_message()


async def _record_usage(message: BetaMessage, agent: AgentRef, emit: Emit, cost: RunCost) -> None:
    counts = message_token_counts(message)
    response_cost = sum(tokens_cost(entry) for entry in counts)
    run_total = cost.add(response_cost)
    await emit(
        agent,
        Usage(
            type="usage",
            model=message.model,
            input_tokens=sum(entry.input_tokens for entry in counts),
            output_tokens=sum(entry.output_tokens for entry in counts),
            cache_read_input_tokens=sum(entry.cache_read_input_tokens for entry in counts),
            cache_creation_input_tokens=sum(entry.cache_creation_input_tokens for entry in counts),
            cost_usd=response_cost,
            run_cost_usd=run_total,
        ),
    )
    cost.check_budget()


async def _handle_tool_uses(
    role: Role,
    tool_uses: list[BetaToolUseBlock],
    workspace_names: frozenset[str],
    run_tool: RunTool,
    ask_user: AskUser | None,
    agent: AgentRef,
    emit: Emit,
) -> tuple[BaseModel | None, list[BetaToolResultBlockParam]]:
    """Returns the deliverable when the agent handed it in, else one result per tool use."""
    for block in tool_uses:
        await emit(
            agent,
            ToolCall(type="tool_call", tool_use_id=block.id, name=block.name, input=block.input),
        )

    submits = [block for block in tool_uses if block.name == role.submit_tool]
    if len(submits) == 1 and len(tool_uses) == 1:
        checked = validate_deliverable(role, submits[0].input)
        if isinstance(checked, BaseModel):
            return checked, []
        output = ToolOutput(text=checked, is_error=True)
        await _emit_result(agent, emit, submits[0], output)
        return None, [tool_result_block(submits[0].id, output)]

    # The user answers one set of questions at a time, so only the turn's first ask_user
    # reaches them; a second one running beside it would wait forever.
    asks = [block.id for block in tool_uses if block.name == ASK_USER_TOOL]
    extra_asks = frozenset(asks[1:])

    async def run_one(block: BetaToolUseBlock) -> BetaToolResultBlockParam:
        if block.id in extra_asks:
            output = ToolOutput(
                text=(
                    f"Only your first {ASK_USER_TOOL} call of this turn went to the user. "
                    "Ask all your questions in one call. This call was not shown."
                ),
                is_error=True,
            )
        elif block.name == role.submit_tool:
            output = ToolOutput(
                text=(
                    f"Call {role.submit_tool} on its own, after your other tool calls have "
                    "returned. It was not accepted."
                ),
                is_error=True,
            )
        else:
            output = await _run_tool(role, block, workspace_names, run_tool, ask_user)
        await _emit_result(agent, emit, block, output)
        return tool_result_block(block.id, output)

    # Tools of one turn run concurrently; a tool that cannot run at all fails the step and
    # cancels the others. Re-raise that first failure itself, not the group around it.
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(run_one(block)) for block in tool_uses]
    except ExceptionGroup as failures:
        raise failures.exceptions[0] from failures
    return None, [task.result() for task in tasks]


async def _run_tool(
    role: Role,
    block: BetaToolUseBlock,
    workspace_names: frozenset[str],
    run_tool: RunTool,
    ask_user: AskUser | None,
) -> ToolOutput:
    if block.name == ASK_USER_TOOL and ask_user is not None:
        questions = parse_questions(block.input)
        if isinstance(questions, str):
            return ToolOutput(text=questions, is_error=True)
        answers = await ask_user(questions)
        return ToolOutput(text=format_answers(questions, answers), is_error=False)
    if block.name in workspace_names:
        return await run_tool(block.name, block.input)
    available = ", ".join(sorted(role.tools))
    return ToolOutput(
        text=f"There is no tool named {block.name}. Available tools: {available}.",
        is_error=True,
    )


async def _emit_result(
    agent: AgentRef, emit: Emit, block: BetaToolUseBlock, output: ToolOutput
) -> None:
    await emit(
        agent,
        ToolResult(
            type="tool_result",
            tool_use_id=block.id,
            name=block.name,
            is_error=output.is_error,
            output=output.text,
        ),
    )
