from datetime import UTC, datetime

import pytest

from app.schemas.artifacts import AcceptanceCriterion, Review, Spec, Task
from app.schemas.run import RunCreate, RunSettings
from app.store import runs
from app.store.db import create_tables


@pytest.fixture(autouse=True)
def tables() -> None:
    create_tables()


def _create() -> str:
    body = RunCreate(
        idea="A command line todo list with add, list and done",
        constraints="Python, no external dependencies",
        settings=RunSettings(auto_approve=True, budget_usd=2.5),
    )
    return runs.create_run(body).id


def _task(task_id: str, status: str = "pending") -> Task:
    return Task.model_validate(
        {
            "id": task_id,
            "title": f"Task {task_id}",
            "description": "Implement it",
            "owned_files": [f"{task_id.lower()}.py"],
            "depends_on": [],
            "status": status,
            "kind": "build",
            "source": "design",
            "iteration": 0,
        }
    )


def test_create_run_starts_in_spec_phase() -> None:
    run = runs.get_run(_create())
    assert run is not None
    assert run.phase == "spec"
    assert run.status == "running"
    assert run.open_gate is None
    assert run.cost_usd == 0
    assert run.settings.auto_approve is True
    assert run.settings.budget_usd == 2.5
    assert run.created_at.tzinfo is not None
    assert run.finished_at is None
    assert run.failure_reason is None


def test_get_unknown_run_returns_none() -> None:
    assert runs.get_run("missing") is None
    assert runs.get_run_detail("missing") is None


def test_update_run_changes_only_given_fields() -> None:
    run_id = _create()
    runs.update_run(run_id, phase="design", open_gate="design", cost_usd=0.42)

    updated = runs.update_run(run_id, open_gate=None)

    assert updated.phase == "design"
    assert updated.open_gate is None
    assert updated.cost_usd == 0.42
    assert updated.status == "running"
    assert runs.get_run(run_id) == updated


def test_update_run_sets_finish_fields() -> None:
    run_id = _create()
    finished = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

    run = runs.update_run(
        run_id, status="failed", finished_at=finished, failure_reason="Budget reached"
    )

    assert run.status == "failed"
    assert run.finished_at == finished
    assert run.failure_reason == "Budget reached"


def test_update_unknown_run_raises() -> None:
    with pytest.raises(runs.RunNotFoundError):
        runs.update_run("missing", phase="design")


def test_detail_has_latest_artifacts_and_tasks_in_first_saved_order() -> None:
    run_id = _create()
    first_spec = Spec(
        summary="Todo CLI",
        user_stories=["As a user I add a todo"],
        acceptance_criteria=[AcceptanceCriterion(id="AC1", text="add stores a todo")],
        out_of_scope=[],
    )
    runs.save_artifact(run_id, first_spec)
    runs.save_artifact(run_id, first_spec.model_copy(update={"summary": "Todo CLI, edited"}))
    runs.save_artifact(run_id, Review(verdict="approve", comments=[]))
    runs.save_task(run_id, _task("T2"))
    runs.save_task(run_id, _task("T1"))
    runs.save_task(run_id, _task("T2", status="done"))

    detail = runs.get_run_detail(run_id)

    assert detail is not None
    assert detail.spec is not None
    assert detail.spec.summary == "Todo CLI, edited"
    assert detail.design is None
    assert detail.test_report is None
    assert detail.review == Review(verdict="approve", comments=[])
    assert [(task.id, task.status) for task in detail.tasks] == [("T2", "done"), ("T1", "pending")]


def test_saving_for_unknown_run_raises() -> None:
    with pytest.raises(runs.RunNotFoundError):
        runs.save_task("missing", _task("T1"))
    with pytest.raises(runs.RunNotFoundError):
        runs.save_artifact("missing", Review(verdict="approve", comments=[]))


def test_list_runs_newest_first() -> None:
    assert runs.list_runs() == []
    ids = [_create() for _ in range(3)]
    listed = runs.list_runs()
    assert [run.id for run in listed] == ids[::-1]
    assert listed[0] == runs.get_run(ids[-1])
