"""Events: the persisted, streamed record of everything that happens in a run.

`Event.payload` is a union discriminated by `payload.type`.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.artifacts import Design, Review, Spec, Task, TaskResult, TestReport
from app.schemas.run import ClarifyingQuestion, GateKind, RunPhase

AgentRole = Literal["pm", "architect", "engineer", "qa", "reviewer"]


class EventModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentRef(EventModel):
    role: AgentRole
    instance: int = Field(ge=1, description="Distinguishes parallel engineers; 1 otherwise")


class PhaseChanged(EventModel):
    type: Literal["phase_changed"]
    phase: RunPhase


class AgentStarted(EventModel):
    type: Literal["agent_started"]
    task_id: str | None


class AgentFinished(EventModel):
    type: Literal["agent_finished"]
    task_id: str | None


class AgentTextDelta(EventModel):
    type: Literal["agent_text_delta"]
    text: str


class ToolCall(EventModel):
    type: Literal["tool_call"]
    tool_use_id: str
    name: str
    input: dict[str, Any]


class ToolResult(EventModel):
    type: Literal["tool_result"]
    tool_use_id: str
    name: str
    is_error: bool
    output: str = Field(description="Byte-capped text returned to the agent")


class SpecSubmitted(EventModel):
    type: Literal["spec_submitted"]
    spec: Spec


class DesignSubmitted(EventModel):
    type: Literal["design_submitted"]
    design: Design


class TaskResultSubmitted(EventModel):
    type: Literal["task_result_submitted"]
    result: TaskResult


class TestReportSubmitted(EventModel):
    type: Literal["test_report_submitted"]
    report: TestReport


class ReviewSubmitted(EventModel):
    type: Literal["review_submitted"]
    review: Review


class TaskUpdated(EventModel):
    type: Literal["task_updated"]
    task: Task


class CommitCreated(EventModel):
    type: Literal["commit_created"]
    commit: str
    message: str


class GateOpened(EventModel):
    type: Literal["gate_opened"]
    gate: GateKind


class GateResolved(EventModel):
    type: Literal["gate_resolved"]
    gate: GateKind
    edited: bool


class QuestionsAsked(EventModel):
    type: Literal["questions_asked"]
    questions: list[ClarifyingQuestion]


class QuestionsAnswered(EventModel):
    type: Literal["questions_answered"]


class Usage(EventModel):
    type: Literal["usage"]
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    cache_read_input_tokens: int = Field(ge=0)
    cache_creation_input_tokens: int = Field(ge=0)
    cost_usd: float = Field(ge=0, description="Cost of this response")
    run_cost_usd: float = Field(ge=0, description="Cumulative cost of the run")


class RunFinished(EventModel):
    type: Literal["run_finished"]
    status: Literal["succeeded", "cancelled"]


class RunFailed(EventModel):
    type: Literal["run_failed"]
    reason: str = Field(description="Readable explanation shown to the user")


EventPayload = Annotated[
    PhaseChanged
    | AgentStarted
    | AgentFinished
    | AgentTextDelta
    | ToolCall
    | ToolResult
    | SpecSubmitted
    | DesignSubmitted
    | TaskResultSubmitted
    | TestReportSubmitted
    | ReviewSubmitted
    | TaskUpdated
    | CommitCreated
    | GateOpened
    | GateResolved
    | QuestionsAsked
    | QuestionsAnswered
    | Usage
    | RunFinished
    | RunFailed,
    Field(discriminator="type"),
]


class Event(EventModel):
    run_id: str
    seq: int = Field(ge=1, description="Position of the event within its run, from 1")
    timestamp: datetime
    agent: AgentRef | None = Field(description="The agent that caused the event, if any")
    payload: EventPayload
