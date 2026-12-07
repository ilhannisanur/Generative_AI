import asyncio
from typing import Any

import pytest
from anthropic.types.beta import BetaToolParam

from app.agents.roles import ASK_USER_TOOL, Role
from app.llm.client import make_async_client
from app.llm.cost import RunCost
from app.llm.loop import ToolOutput, run_agent
from app.schemas.artifacts import TaskResult
from app.schemas.events import AgentRef, EventPayload
from app.schemas.run import Answer, ClarifyingQuestion

EXPECTED_CODE = "K7-PLOVER"

READ_CODE: BetaToolParam = {
    "name": "read_code",
    "description": "Return the access code stored under a label.",
    "input_schema": {
        "type": "object",
        "properties": {"label": {"type": "string", "description": "Label of the code"}},
        "required": ["label"],
        "additionalProperties": False,
    },
}

ROLE = Role(
    name="engineer",
    system_prompt=(
        "You are an agent in an automated test of a tool harness. First ask the user, with "
        "ask_user, one question: which label to use. Then read the code under that label with "
        "read_code. Finish by calling submit_task_result with task_id T1, the code as the "
        "summary, an empty files_changed list and empty notes."
    ),
    tools=("read_code", ASK_USER_TOOL),
    deliverable=TaskResult,
    submit_tool="submit_task_result",
    effort="low",
)


@pytest.mark.llm
def test_agent_asks_runs_a_tool_and_submits() -> None:
    events: list[EventPayload] = []
    tool_inputs: list[dict[str, Any]] = []
    asked: list[list[ClarifyingQuestion]] = []

    async def emit(agent: AgentRef, payload: EventPayload) -> None:
        events.append(payload)

    async def run_tool(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        tool_inputs.append(tool_input)
        if tool_input.get("label") == "deploy":
            return ToolOutput(text=EXPECTED_CODE, is_error=False)
        return ToolOutput(text="No code under that label.", is_error=True)

    async def ask_user(questions: list[ClarifyingQuestion]) -> list[Answer]:
        asked.append(questions)
        return [Answer(question_id=question.id, text="deploy") for question in questions]

    async def scenario() -> TaskResult:
        cost = RunCost(budget_usd=2.0)
        result = await run_agent(
            ROLE,
            1,
            "Start the task.",
            client=make_async_client(),
            workspace_tools=[READ_CODE],
            run_tool=run_tool,
            emit=emit,
            cost=cost,
            ask_user=ask_user,
        )
        assert isinstance(result, TaskResult)
        assert cost.spent_usd > 0
        return result

    result = asyncio.run(scenario())

    assert result.task_id == "T1"
    assert EXPECTED_CODE in result.summary
    assert len(asked) == 1
    assert {"label": "deploy"} in tool_inputs
    types = [event.type for event in events]
    assert "tool_call" in types
    assert "tool_result" in types
    assert "usage" in types
    assert types[-1] == "task_result_submitted"
