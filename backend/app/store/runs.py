"""Runs, their current artifacts and their tasks."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlalchemy import literal_column, or_
from sqlmodel import Session, col, select

from app.schemas.artifacts import Design, Review, Spec, Task, TestReport
from app.schemas.events import RunFailed
from app.schemas.run import GateKind, Run, RunCreate, RunDetail, RunPhase, RunStatus
from app.store.db import get_engine
from app.store.events import append_event
from app.store.tables import ArtifactRow, RunRow, TaskRow, utc_now

Artifact = Spec | Design | TestReport | Review

_ARTIFACT_KINDS: dict[type[Artifact], str] = {
    Spec: "spec",
    Design: "design",
    TestReport: "test_report",
    Review: "review",
}

# Statuses of a run that has not ended yet.
ACTIVE_STATUSES: tuple[RunStatus, ...] = ("running", "waiting_for_user")


class RunNotFoundError(LookupError):
    def __init__(self, run_id: str) -> None:
        super().__init__(f"There is no run with ID {run_id!r}")
        self.run_id = run_id


class _Unset:
    """Marks an `update_run` argument that was not given, since None is a valid value."""


_UNSET: Any = _Unset()


def _to_run(row: RunRow) -> Run:
    return Run.model_validate(row, from_attributes=True)


def _get_row(session: Session, run_id: str) -> RunRow:
    row = session.get(RunRow, run_id)
    if row is None:
        raise RunNotFoundError(run_id)
    return row


def create_run(body: RunCreate) -> Run:
    row = RunRow(
        id=uuid.uuid4().hex,
        idea=body.idea,
        constraints=body.constraints,
        settings=body.settings.model_dump(mode="json"),
        phase="spec",
        status="running",
    )
    with Session(get_engine()) as session:
        session.add(row)
        session.commit()
        session.refresh(row)
        return _to_run(row)


def get_run(run_id: str) -> Run | None:
    with Session(get_engine()) as session:
        row = session.get(RunRow, run_id)
        return None if row is None else _to_run(row)


def list_runs() -> list[Run]:
    """Every run, newest first."""
    with Session(get_engine()) as session:
        rows = session.exec(
            select(RunRow).order_by(col(RunRow.created_at).desc(), literal_column("rowid").desc())
        )
        return [_to_run(row) for row in rows]


def get_run_detail(run_id: str) -> RunDetail | None:
    with Session(get_engine()) as session:
        row = session.get(RunRow, run_id)
        if row is None:
            return None
        artifacts = {
            artifact.kind: artifact.data
            for artifact in session.exec(select(ArtifactRow).where(ArtifactRow.run_id == run_id))
        }
        # rowid keeps the order in which tasks were first saved; updates do not move a task.
        task_rows = session.exec(
            select(TaskRow).where(TaskRow.run_id == run_id).order_by(literal_column("rowid"))
        )
        return RunDetail(
            **_to_run(row).model_dump(),
            spec=_load(Spec, artifacts.get("spec")),
            design=_load(Design, artifacts.get("design")),
            tasks=[Task.model_validate(task.data) for task in task_rows],
            test_report=_load(TestReport, artifacts.get("test_report")),
            review=_load(Review, artifacts.get("review")),
        )


def _load[M: BaseModel](model: type[M], data: dict[str, Any] | None) -> M | None:
    return None if data is None else model.model_validate(data)


def update_run(
    run_id: str,
    *,
    phase: RunPhase = _UNSET,
    status: RunStatus = _UNSET,
    open_gate: GateKind | None = _UNSET,
    cost_usd: float = _UNSET,
    finished_at: datetime | None = _UNSET,
    failure_reason: str | None = _UNSET,
) -> Run:
    """Changes only the fields that are given."""
    changes = {
        name: value
        for name, value in {
            "phase": phase,
            "status": status,
            "open_gate": open_gate,
            "cost_usd": cost_usd,
            "finished_at": finished_at,
            "failure_reason": failure_reason,
        }.items()
        if value is not _UNSET
    }
    with Session(get_engine()) as session:
        row = _get_row(session, run_id)
        for name, value in changes.items():
            setattr(row, name, value)
        # Validate before committing, so an invalid value never reaches the database.
        run = _to_run(row)
        session.commit()
        return run


def save_artifact(run_id: str, artifact: Artifact) -> None:
    """Stores the run's current spec, design, test report or review, replacing the previous one."""
    kind = _ARTIFACT_KINDS[type(artifact)]
    data = artifact.model_dump(mode="json")
    with Session(get_engine()) as session:
        _get_row(session, run_id)
        row = session.exec(
            select(ArtifactRow).where(ArtifactRow.run_id == run_id, ArtifactRow.kind == kind)
        ).first()
        if row is None:
            session.add(ArtifactRow(run_id=run_id, kind=kind, data=data))
        else:
            row.data = data
            row.updated_at = utc_now()
        session.commit()


def save_task(run_id: str, task: Task) -> None:
    """Stores a task, replacing an earlier version with the same ID."""
    data = task.model_dump(mode="json")
    with Session(get_engine()) as session:
        _get_row(session, run_id)
        row = session.get(TaskRow, (run_id, task.id))
        if row is None:
            session.add(TaskRow(run_id=run_id, task_id=task.id, data=data))
        else:
            row.data = data
            row.updated_at = utc_now()
        session.commit()


INTERRUPTED_REASON = "The server stopped while this run was in progress."


async def fail_interrupted_runs() -> list[str]:
    """Called on startup: a run that was working when the server stopped can never resume.

    A run waiting at the final gate is left waiting: its work is done, and accepting it
    needs no orchestrator. Returns the IDs of the runs it failed.
    """
    with Session(get_engine()) as session:
        run_ids = list(
            session.exec(
                select(RunRow.id).where(
                    col(RunRow.status).in_(ACTIVE_STATUSES),
                    or_(col(RunRow.open_gate).is_(None), col(RunRow.open_gate) != "final"),
                )
            )
        )
    for run_id in run_ids:
        update_run(
            run_id,
            status="failed",
            open_gate=None,
            finished_at=utc_now(),
            failure_reason=INTERRUPTED_REASON,
        )
        await append_event(run_id, None, RunFailed(type="run_failed", reason=INTERRUPTED_REASON))
    return run_ids
