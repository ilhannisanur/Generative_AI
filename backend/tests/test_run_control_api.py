"""The approvals, answers and cancel endpoints against the real orchestrator entry points.

Runs are not executed: each test puts the run's orchestrator state in place on the app's
event loop, as a run waiting at a gate or for answers would have it.
"""

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import orchestrator
from app.api.runs import RUN_NOT_FOUND
from app.main import create_app
from app.orchestrator import run as orchestrator_run
from app.orchestrator.run import NO_GATE, NO_QUESTIONS, RUN_OVER
from app.schemas.artifacts import Spec
from app.schemas.run import ClarifyingQuestion, GateKind, Run, RunCreate, SpecApproval
from app.store import events as events_store
from app.store import runs
from app.store.db import create_tables

SPEC = Spec(
    summary="A command line calculator that adds two numbers.",
    user_stories=["As a user, I want to add two numbers, so that I get their sum"],
    acceptance_criteria=[{"id": "AC1", "text": "calc 2 3 prints 5"}],
    out_of_scope=[],
)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr(orchestrator, "start_run", lambda run_id: None)
    with TestClient(create_app()) as test_client:
        yield test_client
    orchestrator_run._runs.clear()


def _run(client: TestClient) -> Run:
    return runs.create_run(RunCreate(idea="A command line calculator that adds numbers"))


def _waiting(
    client: TestClient,
    run_id: str,
    *,
    gate: GateKind | None = None,
    questions: list[ClarifyingQuestion] | None = None,
) -> orchestrator_run._Control:
    """The orchestrator state of a run waiting at `gate` or for answers to `questions`."""

    async def setup() -> orchestrator_run._Control:
        loop = asyncio.get_running_loop()
        control = orchestrator_run._Control()
        if gate is not None:
            control.gate, control.approval = gate, loop.create_future()
        if questions is not None:
            control.questions, control.answers = questions, loop.create_future()
        orchestrator_run._runs[run_id] = control
        return control

    runs.update_run(run_id, status="waiting_for_user", open_gate=gate)
    assert client.portal is not None
    return client.portal.call(setup)


def _post(client: TestClient, run_id: str, action: str, body: Any = None) -> Any:
    return client.post(f"/api/runs/{run_id}/{action}", json=body)


def test_approval_with_an_edit_resumes_the_run(client: TestClient) -> None:
    run = _run(client)
    control = _waiting(client, run.id, gate="spec")
    edited = SPEC.model_copy(update={"summary": "Edited by the user."})

    response = _post(
        client, run.id, "approvals", {"gate": "spec", "edited_spec": edited.model_dump()}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "running"
    assert response.json()["open_gate"] is None
    assert control.approval is not None
    approval = control.approval.result()
    assert isinstance(approval, SpecApproval)
    assert approval.edited_spec == edited
    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.spec == edited


def test_approval_conflicts_and_bad_edits(client: TestClient) -> None:
    run = _run(client)
    assert _post(client, run.id, "approvals", {"gate": "final"}).json() == {"detail": NO_GATE}

    _waiting(client, run.id, gate="design")
    wrong_gate = _post(client, run.id, "approvals", {"gate": "final"})
    assert wrong_gate.status_code == 409
    assert wrong_gate.json() == {
        "detail": "This run is waiting for your approval of the design, not of the finished "
        "project."
    }

    _waiting(client, run.id, gate="spec")
    no_criteria = SPEC.model_copy(update={"acceptance_criteria": []}).model_dump()
    bad_edit = _post(client, run.id, "approvals", {"gate": "spec", "edited_spec": no_criteria})
    assert bad_edit.status_code == 400
    assert "Add at least one acceptance criterion." in bad_edit.json()["detail"]

    assert _post(client, run.id, "approvals", {"gate": "spec"}).status_code == 200
    again = _post(client, run.id, "approvals", {"gate": "spec"})
    assert again.status_code == 409
    assert again.json() == {"detail": NO_GATE}


def test_answers_resume_the_run(client: TestClient) -> None:
    run = _run(client)
    control = _waiting(client, run.id, questions=[ClarifyingQuestion(id="Q1", text="Which?")])

    response = _post(
        client, run.id, "answers", {"answers": [{"question_id": "Q1", "text": "Integers"}]}
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "running"
    assert control.answers is not None
    assert [answer.model_dump() for answer in control.answers.result()] == [
        {"question_id": "Q1", "text": "Integers"}
    ]


def test_answers_conflicts_and_unknown_questions(client: TestClient) -> None:
    run = _run(client)
    body = {"answers": [{"question_id": "Q1", "text": "Integers"}]}
    response = _post(client, run.id, "answers", body)
    assert response.status_code == 409
    assert response.json() == {"detail": NO_QUESTIONS}

    _waiting(client, run.id, questions=[ClarifyingQuestion(id="Q1", text="Which?")])
    unknown = _post(client, run.id, "answers", {"answers": [{"question_id": "Q9", "text": "x"}]})
    assert unknown.status_code == 400
    assert unknown.json() == {"detail": "Some answers are for questions that were not asked."}

    assert _post(client, run.id, "answers", body).status_code == 200
    assert _post(client, run.id, "answers", body).status_code == 409


def test_cancel_stops_the_run_once(client: TestClient) -> None:
    run = _run(client)

    async def never_ends() -> None:
        await asyncio.Event().wait()

    async def waiting_run() -> None:
        control = orchestrator_run._Control()
        control.task = asyncio.get_running_loop().create_task(never_ends())
        orchestrator_run._runs[run.id] = control

    assert client.portal is not None
    client.portal.call(waiting_run)

    response = _post(client, run.id, "cancel")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    assert response.json()["finished_at"] is not None

    again = _post(client, run.id, "cancel")
    assert again.status_code == 409
    assert again.json() == {"detail": RUN_OVER}


def test_unknown_run_is_404_for_every_action(client: TestClient) -> None:
    bodies = {
        "approvals": {"gate": "final"},
        "answers": {"answers": [{"question_id": "Q1", "text": "x"}]},
        "cancel": None,
    }
    for action, body in bodies.items():
        response = _post(client, "missing", action, body)
        assert response.status_code == 404, action
        assert response.json() == {"detail": RUN_NOT_FOUND}


def test_invalid_bodies_are_422(client: TestClient) -> None:
    run = _run(client)
    assert _post(client, run.id, "approvals", {"gate": "later"}).status_code == 422
    assert _post(client, run.id, "answers", {"answers": []}).status_code == 422


def _finished_before_restart() -> str:
    """A run that waited at the final gate when the server stopped."""
    create_tables()
    run_id = runs.create_run(RunCreate(idea="A command line calculator that adds numbers")).id
    runs.update_run(run_id, phase="done", status="waiting_for_user", open_gate="final")
    return run_id


def _event_types(run_id: str) -> list[str]:
    return [event.payload.type for event in events_store._stored_after(run_id, 0)]


def test_final_gate_can_be_accepted_after_a_restart(client: TestClient) -> None:
    run_id = _finished_before_restart()
    with TestClient(create_app()) as restarted:
        assert restarted.get(f"/api/runs/{run_id}").json()["status"] == "waiting_for_user"

        wrong_gate = _post(restarted, run_id, "approvals", {"gate": "spec"})
        assert wrong_gate.status_code == 409
        assert wrong_gate.json() == {
            "detail": "This run is waiting for your approval of the finished project, not of "
            "the specification."
        }

        accepted = _post(restarted, run_id, "approvals", {"gate": "final"})
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["status"] == "succeeded"
        assert accepted.json()["open_gate"] is None
        assert accepted.json()["finished_at"] is not None

        again = _post(restarted, run_id, "approvals", {"gate": "final"})
        assert again.status_code == 409
        assert again.json() == {"detail": NO_GATE}
    assert _event_types(run_id) == ["gate_resolved", "run_finished"]


def test_final_gate_can_be_cancelled_after_a_restart(client: TestClient) -> None:
    run_id = _finished_before_restart()
    with TestClient(create_app()) as restarted:
        cancelled = _post(restarted, run_id, "cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"

        again = _post(restarted, run_id, "cancel")
        assert again.status_code == 409
        assert again.json() == {"detail": RUN_OVER}
    assert _event_types(run_id) == ["run_finished"]
