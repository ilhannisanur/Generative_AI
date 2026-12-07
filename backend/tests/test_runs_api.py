from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import orchestrator
from app.api.runs import RUN_NOT_FOUND, WS_RUN_NOT_FOUND
from app.main import create_app
from app.schemas.events import AgentRef, AgentTextDelta, EventPayload, RunFinished
from app.schemas.run import RunCreate
from app.store import runs
from app.store.db import create_tables
from app.store.events import append_event

ENGINEER = AgentRef(role="engineer", instance=1)
IDEA = {"idea": "A command line todo list with add, list and done"}


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """IDs of the runs the API started. Runs are not executed: these tests cover the API."""
    run_ids: list[str] = []
    monkeypatch.setattr(orchestrator, "start_run", run_ids.append)
    return run_ids


@pytest.fixture
def client(started: list[str]) -> Iterator[TestClient]:
    with TestClient(create_app()) as test_client:
        yield test_client


def _create(client: TestClient) -> str:
    response = client.post("/api/runs", json=IDEA)
    assert response.status_code == 201
    run_id: str = response.json()["id"]
    return run_id


def _append(client: TestClient, run_id: str, payload: EventPayload) -> None:
    # Appends on the app's event loop, as the orchestrator does.
    assert client.portal is not None
    client.portal.call(append_event, run_id, ENGINEER, payload)


def _text(text: str) -> AgentTextDelta:
    return AgentTextDelta(type="agent_text_delta", text=text)


def _seqs(messages: list[dict[str, Any]]) -> list[int]:
    return [message["seq"] for message in messages]


def test_create_and_get_run(client: TestClient, started: list[str]) -> None:
    response = client.post(
        "/api/runs",
        json={**IDEA, "constraints": "Python only", "settings": {"max_parallel_engineers": 1}},
    )
    assert response.status_code == 201
    run = response.json()
    assert run["phase"] == "spec"
    assert run["status"] == "running"
    assert run["constraints"] == "Python only"
    assert run["settings"]["max_parallel_engineers"] == 1
    assert run["settings"]["auto_approve"] is False
    assert started == [run["id"]]

    detail = client.get(f"/api/runs/{run['id']}")
    assert detail.status_code == 200
    assert detail.json() == {
        **run,
        "spec": None,
        "design": None,
        "tasks": [],
        "test_report": None,
        "review": None,
    }


def test_create_rejects_invalid_body(client: TestClient, started: list[str]) -> None:
    assert client.post("/api/runs", json={"idea": "short"}).status_code == 422
    unknown_field = {**IDEA, "priority": "high"}
    assert client.post("/api/runs", json=unknown_field).status_code == 422
    assert started == []


def test_list_runs_newest_first(client: TestClient) -> None:
    assert client.get("/api/runs").json() == []
    first = client.post("/api/runs", json=IDEA).json()
    second = client.post("/api/runs", json={**IDEA, "constraints": "Python only"}).json()

    response = client.get("/api/runs")
    assert response.status_code == 200
    assert response.json() == [second, first]


def test_get_unknown_run_is_404(client: TestClient) -> None:
    response = client.get("/api/runs/missing")
    assert response.status_code == 404
    assert response.json() == {"detail": RUN_NOT_FOUND}


def test_ws_replays_from_seq_and_closes_after_final_event(client: TestClient) -> None:
    run_id = _create(client)
    for text in ("one", "two", "three"):
        _append(client, run_id, _text(text))
    _append(client, run_id, RunFinished(type="run_finished", status="succeeded"))

    with client.websocket_connect(f"/api/runs/{run_id}/events?after_seq=1") as ws:
        messages = [ws.receive_json() for _ in range(3)]
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()

    assert _seqs(messages) == [2, 3, 4]
    assert messages[0]["payload"] == {"type": "agent_text_delta", "text": "two"}
    assert messages[0]["agent"] == {"role": "engineer", "instance": 1}
    assert messages[2]["payload"]["type"] == "run_finished"
    assert closed.value.code == 1000


def test_ws_delivers_live_events_after_replay(client: TestClient) -> None:
    run_id = _create(client)
    _append(client, run_id, _text("stored"))

    with client.websocket_connect(f"/api/runs/{run_id}/events") as ws:
        replayed = ws.receive_json()
        _append(client, run_id, _text("live"))
        live = ws.receive_json()
        _append(client, run_id, RunFinished(type="run_finished", status="cancelled"))
        final = ws.receive_json()
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()

    assert _seqs([replayed, live, final]) == [1, 2, 3]
    assert live["payload"]["text"] == "live"


def test_ws_unknown_run_closes_with_readable_reason(client: TestClient) -> None:
    with (
        client.websocket_connect("/api/runs/missing/events") as ws,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        ws.receive_json()
    assert closed.value.code == WS_RUN_NOT_FOUND
    assert closed.value.reason == RUN_NOT_FOUND


def test_startup_fails_runs_left_running() -> None:
    create_tables()
    run_id = runs.create_run(RunCreate.model_validate(IDEA)).id

    with TestClient(create_app()) as client:
        run = client.get(f"/api/runs/{run_id}").json()

    assert run["status"] == "failed"
    assert run["failure_reason"] == runs.INTERRUPTED_REASON
