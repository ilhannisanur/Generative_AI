"""SQLite tables. Structured fields are stored as JSON validated by the contract models."""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def utc_now() -> datetime:
    return datetime.now(UTC)


class RunRow(SQLModel, table=True):
    __tablename__ = "runs"

    id: str = Field(primary_key=True)
    idea: str
    constraints: str
    settings: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    phase: str
    status: str
    open_gate: str | None = None
    cost_usd: float = 0.0
    created_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
    failure_reason: str | None = None


class EventRow(SQLModel, table=True):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)

    id: int | None = Field(default=None, primary_key=True)
    run_id: str = Field(foreign_key="runs.id", index=True)
    seq: int
    timestamp: datetime = Field(default_factory=utc_now)
    agent: dict[str, Any] | None = Field(default=None, sa_column=Column(JSON, nullable=True))
    payload: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))


class ArtifactRow(SQLModel, table=True):
    """Current version of a run's spec, design, test report or review."""

    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("run_id", "kind"),)

    id: int | None = Field(default=None, primary_key=True)
    run_id: str = Field(foreign_key="runs.id", index=True)
    kind: str
    data: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utc_now)


class TaskRow(SQLModel, table=True):
    __tablename__ = "tasks"

    run_id: str = Field(foreign_key="runs.id", primary_key=True)
    task_id: str = Field(primary_key=True)
    data: dict[str, Any] = Field(sa_column=Column(JSON, nullable=False))
    updated_at: datetime = Field(default_factory=utc_now)
