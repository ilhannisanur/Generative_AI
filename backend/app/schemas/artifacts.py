"""Deliverables produced by the agents.

Agents submit these through strict `submit_*` tools, so every model forbids extra fields
and has no optional-with-default fields: strict tool schemas require every property.
"""

from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AcceptanceCriterion(Contract):
    id: str = Field(description="Short stable identifier, for example AC1")
    text: str = Field(description="One testable statement of expected behaviour")


class Spec(Contract):
    """Produced by the PM agent."""

    summary: str
    user_stories: list[str]
    acceptance_criteria: list[AcceptanceCriterion]
    out_of_scope: list[str]


class ModuleInterface(Contract):
    module: str = Field(description="Path of the module, relative to the workspace root")
    description: str
    signatures: list[str] = Field(description="Public functions, classes or endpoints")


class TaskPlan(Contract):
    """A unit of work as planned by the Architect."""

    id: str = Field(description="Short stable identifier, for example T1")
    title: str
    description: str
    owned_files: list[str] = Field(
        description="Workspace-relative paths this task may create or modify"
    )
    depends_on: list[str] = Field(description="Ids of tasks that must finish first")


class Design(Contract):
    """Produced by the Architect agent."""

    stack: str = Field(description="Language, runtime, libraries and test framework")
    file_tree: list[str] = Field(description="Workspace-relative paths of all planned files")
    interfaces: list[ModuleInterface]
    test_command: str = Field(description="Shell command run from the workspace root")
    tasks: list[TaskPlan]


TaskStatus = Literal["pending", "in_progress", "done", "failed"]
TaskKind = Literal["build", "fix"]
TaskSource = Literal["design", "test_failure", "review"]


class Task(Contract):
    """A task as tracked by the orchestrator."""

    id: str
    title: str
    description: str
    owned_files: list[str]
    depends_on: list[str]
    status: TaskStatus
    kind: TaskKind
    source: TaskSource
    iteration: int = Field(ge=0, description="Build-test-review cycle that created the task")


class TaskResult(Contract):
    """Produced by an Engineer agent at the end of a task."""

    task_id: str
    summary: str
    files_changed: list[str]
    notes: str


class TestFailure(Contract):
    __test__: ClassVar[bool] = False  # not a pytest test class

    test: str
    message: str
    related_task_ids: list[str]


class TestReport(Contract):
    """Produced by the QA agent."""

    __test__: ClassVar[bool] = False  # not a pytest test class

    command: str
    exit_code: int
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    failures: list[TestFailure]


ReviewVerdict = Literal["approve", "request_changes"]
CommentSeverity = Literal["blocker", "major", "minor"]


class ReviewComment(Contract):
    file: str
    line: int | None = Field(description="1-based line number, or null for the whole file")
    text: str
    severity: CommentSeverity


class Review(Contract):
    """Produced by the Reviewer agent."""

    verdict: ReviewVerdict
    comments: list[ReviewComment]
