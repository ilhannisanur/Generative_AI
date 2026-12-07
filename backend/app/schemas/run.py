"""Runs and the request/response models of the HTTP API."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.artifacts import Design, Review, Spec, Task, TestReport

RunPhase = Literal["spec", "design", "build", "test", "review", "done"]
RunStatus = Literal["running", "waiting_for_user", "succeeded", "failed", "cancelled"]
GateKind = Literal["spec", "design", "final"]


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RunSettings(ApiModel):
    auto_approve: bool = False
    max_parallel_engineers: int = Field(default=2, ge=1, le=4)
    max_iterations: int = Field(default=3, ge=1, le=5)
    budget_usd: float = Field(default=5.0, gt=0, le=50)


class RunCreate(ApiModel):
    idea: str = Field(min_length=10, max_length=4000)
    constraints: str = Field(default="", max_length=2000)
    settings: RunSettings = Field(default_factory=RunSettings)


class Run(ApiModel):
    id: str
    idea: str
    constraints: str
    settings: RunSettings
    phase: RunPhase
    status: RunStatus
    open_gate: GateKind | None
    cost_usd: float
    created_at: datetime
    finished_at: datetime | None
    failure_reason: str | None


class RunDetail(Run):
    """A run with its latest artifacts, as shown on the run page."""

    spec: Spec | None
    design: Design | None
    tasks: list[Task]
    test_report: TestReport | None
    review: Review | None


class ClarifyingQuestion(ApiModel):
    id: str
    text: str


class Answer(ApiModel):
    question_id: str
    text: str = Field(min_length=1, max_length=2000)


class AnswersRequest(ApiModel):
    answers: list[Answer] = Field(min_length=1)


class SpecApproval(ApiModel):
    gate: Literal["spec"]
    edited_spec: Spec | None = Field(
        default=None, description="The user's edited spec; null approves the spec as is"
    )


class DesignApproval(ApiModel):
    gate: Literal["design"]
    edited_design: Design | None = Field(
        default=None, description="The user's edited design; null approves the design as is"
    )


class FinalApproval(ApiModel):
    gate: Literal["final"]


ApprovalRequest = Annotated[
    SpecApproval | DesignApproval | FinalApproval, Field(discriminator="gate")
]


class FileEntry(ApiModel):
    path: str
    type: Literal["file", "dir"]
    size: int | None = Field(description="Size in bytes; null for directories")


class FileContent(ApiModel):
    path: str
    content: str
    truncated: bool


class StepDiff(ApiModel):
    commit: str
    message: str
    diff: str
    truncated: bool


class HealthStatus(ApiModel):
    database: bool
    sandbox_daemon: bool
    sandbox_image: bool
