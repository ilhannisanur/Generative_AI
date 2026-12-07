import asyncio
import contextlib
from collections.abc import Iterator
from typing import Any

import docker
import pytest
from pydantic import BaseModel

from app.agents.roles import ENGINEER, Role
from app.llm.errors import AgentError
from app.llm.loop import RunTool, build_tools
from app.orchestrator import run as orchestrator_run
from app.orchestrator.run import (
    ENGINEER_TASK_ID,
    NOTHING_BUILT,
    SANDBOX_IMAGE_MISSING,
    SANDBOX_UNAVAILABLE,
    UNEXPECTED_FAILURE,
    engineer_message,
    execute_run,
    failure_reason,
    start_run,
)
from app.sandbox.container import container_name, volume_name
from app.schemas.artifacts import TaskResult
from app.schemas.events import Event
from app.schemas.run import Run, RunCreate
from app.store import runs
from app.store.db import create_tables
from app.store.events import stream_events
from app.tools import tool_definitions

IDEA = "A command line tool that prints the sum of the numbers given as arguments"


@pytest.fixture
def run() -> Run:
    create_tables()
    return runs.create_run(RunCreate(idea=IDEA, constraints="Python only"))


async def _events(run_id: str) -> list[Event]:
    return [event async for event in stream_events(run_id, 0)]


def _types(events: list[Event]) -> list[str]:
    return [event.payload.type for event in events]


# --- the Engineer role ---------------------------------------------------------------------


def test_engineer_role_uses_existing_workspace_tools() -> None:
    tools = build_tools(ENGINEER, tool_definitions(ENGINEER.tools))
    names = [tool["name"] for tool in tools]
    assert names == [*ENGINEER.tools, "submit_task_result"]
    assert ENGINEER.deliverable is TaskResult


def test_engineer_prompt_covers_workspace_running_code_and_submitting() -> None:
    prompt = ENGINEER.system_prompt
    assert "/workspace" in prompt
    assert "run_command" in prompt
    assert "submit_task_result" in prompt


def test_engineer_message_carries_idea_constraints_and_task_id(run: Run) -> None:
    message = engineer_message(run)
    assert IDEA in message
    assert "Python only" in message
    assert ENGINEER_TASK_ID in message

    unconstrained = run.model_copy(update={"constraints": "  "})
    assert "no constraints" in engineer_message(unconstrained)


def test_failure_reasons_are_readable() -> None:
    assert failure_reason(AgentError("The engineer gave up.")) == "The engineer gave up."
    assert failure_reason(docker.errors.ImageNotFound("no image")) == SANDBOX_IMAGE_MISSING
    assert failure_reason(docker.errors.DockerException("socket")) == SANDBOX_UNAVAILABLE
    assert failure_reason(KeyError("x")) == UNEXPECTED_FAILURE


# --- failures without a sandbox --------------------------------------------------------------


def _docker_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def from_env() -> docker.DockerClient:
        raise docker.errors.DockerException("Error while fetching server API version")

    monkeypatch.setattr(orchestrator_run.docker, "from_env", from_env)


def test_failure_sets_run_failed_with_readable_reason(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    _docker_unreachable(monkeypatch)

    asyncio.run(execute_run(run.id))

    stored = runs.get_run(run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason == SANDBOX_UNAVAILABLE
    assert stored.finished_at is not None
    events = asyncio.run(_events(run.id))
    assert _types(events) == ["run_failed"]
    assert events[-1].payload.model_dump()["reason"] == SANDBOX_UNAVAILABLE


def test_start_run_keeps_the_task_until_it_ends(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    _docker_unreachable(monkeypatch)

    async def scenario() -> None:
        start_run(run.id)
        (task,) = orchestrator_run._active_runs
        await task
        await asyncio.sleep(0)  # done callbacks run on the next loop iteration
        assert not orchestrator_run._active_runs

    asyncio.run(scenario())
    stored = runs.get_run(run.id)
    assert stored is not None
    assert stored.status == "failed"


# --- with the sandbox; the agent is scripted --------------------------------------------------


@pytest.fixture
def docker_client() -> Iterator[docker.DockerClient]:
    client = docker.from_env()
    yield client
    client.close()


@pytest.fixture
def docker_run(docker_client: docker.DockerClient) -> Iterator[Run]:
    """A run whose sandbox volume is deleted after the test."""
    create_tables()
    run = runs.create_run(RunCreate(idea=IDEA, constraints=""))
    yield run
    with contextlib.suppress(docker.errors.NotFound):
        docker_client.containers.get(container_name(run.id)).remove(force=True)
    with contextlib.suppress(docker.errors.NotFound):
        docker_client.volumes.get(volume_name(run.id)).remove(force=True)


def _assert_container_removed_volume_kept(client: docker.DockerClient, run_id: str) -> None:
    with pytest.raises(docker.errors.NotFound):
        client.containers.get(container_name(run_id))
    client.volumes.get(volume_name(run_id))


@pytest.mark.docker
def test_scripted_engineer_run_succeeds_with_a_commit(
    docker_run: Run, docker_client: docker.DockerClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def engineer(
        role: Role, instance: int, user_message: str, *, run_tool: RunTool, **_: Any
    ) -> BaseModel:
        written = await run_tool(
            "write_file",
            {"path": "sum.py", "content": "import sys\nprint(sum(map(int, sys.argv[1:])))\n"},
        )
        assert not written.is_error, written.text
        ran = await run_tool("run_command", {"command": "python sum.py 2 3", "timeout_s": None})
        assert "5" in ran.text, ran.text
        return TaskResult(
            task_id="T1", summary="Sums its arguments.", files_changed=["sum.py"], notes=""
        )

    monkeypatch.setattr(orchestrator_run, "run_agent", engineer)

    asyncio.run(execute_run(docker_run.id))

    stored = runs.get_run(docker_run.id)
    assert stored is not None
    assert stored.failure_reason is None
    assert stored.status == "succeeded"
    assert stored.phase == "done"
    assert stored.finished_at is not None
    events = asyncio.run(_events(docker_run.id))
    assert _types(events) == [
        "phase_changed",
        "agent_started",
        "agent_finished",
        "commit_created",
        "phase_changed",
        "run_finished",
    ]
    commit = events[3].payload.model_dump()
    assert commit["message"].startswith("Engineer: build the project")
    assert "Sums its arguments." in commit["message"]
    _assert_container_removed_volume_kept(docker_client, docker_run.id)


@pytest.mark.docker
def test_engineer_that_changes_nothing_fails_the_run(
    docker_run: Run, docker_client: docker.DockerClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def idle_engineer(*_: Any, **__: Any) -> BaseModel:
        return TaskResult(task_id="T1", summary="Nothing.", files_changed=[], notes="")

    monkeypatch.setattr(orchestrator_run, "run_agent", idle_engineer)

    asyncio.run(execute_run(docker_run.id))

    stored = runs.get_run(docker_run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason == NOTHING_BUILT
    _assert_container_removed_volume_kept(docker_client, docker_run.id)


@pytest.mark.docker
def test_agent_failure_fails_the_run_and_removes_the_container(
    docker_run: Run, docker_client: docker.DockerClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def failing_engineer(*_: Any, **__: Any) -> BaseModel:
        raise AgentError("The engineer stopped without handing in its work.")

    monkeypatch.setattr(orchestrator_run, "run_agent", failing_engineer)

    asyncio.run(execute_run(docker_run.id))

    stored = runs.get_run(docker_run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason == "The engineer stopped without handing in its work."
    events = asyncio.run(_events(docker_run.id))
    assert _types(events) == ["phase_changed", "agent_started", "run_failed"]
    _assert_container_removed_volume_kept(docker_client, docker_run.id)


# --- end to end with Claude ------------------------------------------------------------------


@pytest.mark.llm
@pytest.mark.docker
def test_small_idea_runs_to_a_succeeded_run_with_a_commit(
    docker_client: docker.DockerClient, docker_run: Run
) -> None:
    asyncio.run(execute_run(docker_run.id))

    stored = runs.get_run(docker_run.id)
    assert stored is not None
    assert stored.failure_reason is None
    assert stored.status == "succeeded"
    assert stored.cost_usd > 0
    events = asyncio.run(_events(docker_run.id))
    types = _types(events)
    assert "task_result_submitted" in types
    assert types.count("commit_created") >= 1
    assert types[-1] == "run_finished"
    _assert_container_removed_volume_kept(docker_client, docker_run.id)
