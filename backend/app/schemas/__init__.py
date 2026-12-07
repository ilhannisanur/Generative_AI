"""Frozen contracts shared by every workstream. See docs/ARCHITECTURE.md § Contracts."""

from pydantic import BaseModel

from app.schemas.artifacts import Design, Review, Spec, Task, TaskResult, TestReport
from app.schemas.events import Event
from app.schemas.run import (
    AnswersRequest,
    DesignApproval,
    FileContent,
    FileEntry,
    FinalApproval,
    HealthStatus,
    Run,
    RunCreate,
    RunDetail,
    SpecApproval,
    StepDiff,
)

# Published in the OpenAPI document even before a route uses them, so the frontend
# can generate types for the whole contract from day one.
CONTRACT_MODELS: tuple[type[BaseModel], ...] = (
    Spec,
    Design,
    Task,
    TaskResult,
    TestReport,
    Review,
    Run,
    RunCreate,
    RunDetail,
    SpecApproval,
    DesignApproval,
    FinalApproval,
    AnswersRequest,
    FileEntry,
    FileContent,
    StepDiff,
    HealthStatus,
    Event,
)
