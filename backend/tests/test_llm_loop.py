import asyncio
import time
from typing import Any

import pytest
from anthropic.types.beta import BetaToolParam, BetaToolUseBlock
from pydantic import BaseModel

from app.agents.roles import ASK_USER_TOOL, Role
from app.llm.loop import (
    ToolOutput,
    _handle_tool_uses,
    build_tools,
    format_answers,
    parse_questions,
    submitted_payload,
    validate_deliverable,
)
from app.schemas.artifacts import TaskResult
from app.schemas.events import AgentRef, EventPayload
from app.schemas.run import Answer, ClarifyingQuestion

LOOKUP: BetaToolParam = {
    "name": "lookup",
    "description": "Look something up.",
    "input_schema": {
        "type": "object",
        "properties": {"key": {"type": "string"}},
        "required": ["key"],
        "additionalProperties": False,
    },
}

ROLE = Role(
    name="engineer",
    system_prompt="You are a test agent.",
    tools=("lookup", ASK_USER_TOOL),
    deliverable=TaskResult,
    submit_tool="submit_task_result",
    effort="low",
)

AGENT = AgentRef(role="engineer", instance=1)
RESULT = {"task_id": "T1", "summary": "done", "files_changed": [], "notes": ""}


def _tool_use(block_id: str, name: str, tool_input: Any) -> BetaToolUseBlock:
    return BetaToolUseBlock(type="tool_use", id=block_id, name=name, input=tool_input)


class Recorder:
    def __init__(self) -> None:
        self.events: list[EventPayload] = []

    async def emit(self, agent: AgentRef, payload: EventPayload) -> None:
        self.events.append(payload)

    def types(self) -> list[str]:
        return [event.type for event in self.events]


async def _lookup(name: str, tool_input: dict[str, Any]) -> ToolOutput:
    await asyncio.sleep(0.05)
    return ToolOutput(text=f"value of {tool_input['key']}", is_error=False)


def _handle(blocks: list[BetaToolUseBlock], recorder: Recorder, run_tool: Any = _lookup) -> Any:
    return asyncio.run(
        _handle_tool_uses(ROLE, blocks, frozenset({"lookup"}), run_tool, None, AGENT, recorder.emit)
    )


def test_build_tools_orders_and_flags_every_tool() -> None:
    tools = build_tools(ROLE, [LOOKUP])
    assert [tool["name"] for tool in tools] == ["lookup", ASK_USER_TOOL, "submit_task_result"]
    assert all(tool.get("strict") and tool.get("eager_input_streaming") for tool in tools)
    submit_schema: Any = tools[-1]["input_schema"]
    assert submit_schema["additionalProperties"] is False
    assert set(submit_schema["required"]) == set(TaskResult.model_fields)


def test_build_tools_is_byte_stable() -> None:
    assert build_tools(ROLE, [LOOKUP]) == build_tools(ROLE, [LOOKUP])


def test_build_tools_rejects_missing_workspace_tool() -> None:
    with pytest.raises(ValueError, match="needs workspace tools"):
        build_tools(ROLE, [])


def test_validate_deliverable_returns_model_or_readable_problem() -> None:
    assert validate_deliverable(ROLE, RESULT) == TaskResult(**RESULT)
    problem = validate_deliverable(ROLE, {"task_id": "T1"})
    assert isinstance(problem, str)
    assert "summary" in problem
    assert "http" not in problem


def test_validate_deliverable_runs_role_check() -> None:
    def no_empty_summary(result: BaseModel) -> str | None:
        assert isinstance(result, TaskResult)
        return "Write a summary." if result.summary == "done" else None

    role = Role(**{**ROLE.__dict__, "check_deliverable": no_empty_summary})
    assert validate_deliverable(role, RESULT) == "Write a summary."


def test_parse_questions_limits() -> None:
    one = {"questions": [{"id": "Q1", "text": "Which OS?"}]}
    assert parse_questions(one) == [ClarifyingQuestion(id="Q1", text="Which OS?")]
    four = {"questions": [{"id": f"Q{i}", "text": "?"} for i in range(4)]}
    assert parse_questions(four) == "Ask between 1 and 3 questions in one call."
    duplicate = {"questions": [{"id": "Q1", "text": "a"}, {"id": "Q1", "text": "b"}]}
    assert parse_questions(duplicate) == "Give every question a unique, non-empty id."
    assert isinstance(parse_questions({"questions": "x"}), str)


def test_format_answers_marks_unanswered_questions() -> None:
    questions = [ClarifyingQuestion(id="Q1", text="A?"), ClarifyingQuestion(id="Q2", text="B?")]
    text = format_answers(questions, [Answer(question_id="Q1", text="yes")])
    assert text == "Q: A?\nA: yes\n\nQ: B?\nA: (no answer given)"


def test_submitted_payload_matches_deliverable() -> None:
    payload = submitted_payload(TaskResult(**RESULT))
    assert payload.type == "task_result_submitted"


def test_submit_alone_returns_deliverable() -> None:
    recorder = Recorder()
    deliverable, results = _handle([_tool_use("t1", "submit_task_result", RESULT)], recorder)
    assert deliverable == TaskResult(**RESULT)
    assert results == []
    assert recorder.types() == ["tool_call"]


def test_invalid_submit_goes_back_as_error() -> None:
    recorder = Recorder()
    deliverable, results = _handle([_tool_use("t1", "submit_task_result", {})], recorder)
    assert deliverable is None
    assert results[0]["is_error"] is True
    assert recorder.types() == ["tool_call", "tool_result"]


def test_parallel_tools_run_concurrently_and_answer_in_order() -> None:
    recorder = Recorder()
    blocks = [_tool_use(f"t{i}", "lookup", {"key": str(i)}) for i in range(5)]
    started = time.monotonic()
    deliverable, results = _handle(blocks, recorder)
    elapsed = time.monotonic() - started
    assert deliverable is None
    assert [result["tool_use_id"] for result in results] == [f"t{i}" for i in range(5)]
    assert [result["content"] for result in results] == [f"value of {i}" for i in range(5)]
    assert elapsed < 0.2, "five 50 ms tools should overlap"


def test_submit_with_other_tools_is_rejected_but_others_run() -> None:
    recorder = Recorder()
    blocks = [
        _tool_use("t1", "lookup", {"key": "a"}),
        _tool_use("t2", "submit_task_result", RESULT),
    ]
    deliverable, results = _handle(blocks, recorder)
    assert deliverable is None
    assert results[0]["is_error"] is False
    assert results[1]["is_error"] is True
    assert "on its own" in str(results[1]["content"])


def test_unknown_tool_is_an_error() -> None:
    _, results = _handle([_tool_use("t1", "delete_everything", {})], Recorder())
    assert results[0]["is_error"] is True
    assert "no tool named delete_everything" in str(results[0]["content"])


def test_tool_that_cannot_run_fails_the_step_with_its_own_error() -> None:
    async def broken(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        raise RuntimeError("sandbox is gone")

    with pytest.raises(RuntimeError, match="sandbox is gone"):
        _handle([_tool_use("t1", "lookup", {"key": "a"})], Recorder(), broken)


def test_only_the_first_ask_user_of_a_turn_reaches_the_user() -> None:
    asked: list[list[str]] = []

    async def ask_user(questions: list[ClarifyingQuestion]) -> list[Answer]:
        asked.append([question.id for question in questions])
        return [Answer(question_id=question.id, text="yes") for question in questions]

    blocks = [
        _tool_use("t1", ASK_USER_TOOL, {"questions": [{"id": "Q1", "text": "Integers only?"}]}),
        _tool_use("t2", ASK_USER_TOOL, {"questions": [{"id": "Q2", "text": "Negative too?"}]}),
    ]
    deliverable, results = asyncio.run(
        _handle_tool_uses(
            ROLE, blocks, frozenset({"lookup"}), _lookup, ask_user, AGENT, Recorder().emit
        )
    )
    assert deliverable is None
    assert asked == [["Q1"]]
    assert results[0]["is_error"] is False
    assert "A: yes" in str(results[0]["content"])
    assert results[1]["is_error"] is True
    assert "Ask all your questions in one call" in str(results[1]["content"])
