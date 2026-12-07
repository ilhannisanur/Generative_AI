"""Runs a project from idea to finished workspace.

A run is one asyncio task on the API's event loop. In this version a single Engineer builds
the idea in the run's sandbox: BUILD, then DONE.

Every outcome ends with exactly one final event: `run_finished` on success, `run_failed`
with a readable reason otherwise. The sandbox container is removed in every outcome; its
volume is kept so the finished workspace can still be browsed.
"""

import asyncio
import logging
from typing import Any

import docker
from anthropic import AsyncAnthropic

from app.agents.roles import ENGINEER
from app.config import get_settings
from app.llm.client import make_async_client
from app.llm.cost import RunCost
from app.llm.errors import AgentError
from app.llm.loop import ToolOutput, run_agent
from app.sandbox.container import Sandbox
from app.sandbox.workspace import commit_step, init_repo
from app.schemas.artifacts import TaskResult
from app.schemas.events import (
    AgentFinished,
    AgentRef,
    AgentStarted,
    CommitCreated,
    EventPayload,
    PhaseChanged,
    RunFailed,
    RunFinished,
)
from app.schemas.run import Run, RunPhase
from app.store import runs
from app.store.events import append_event
from app.store.tables import utc_now
from app.tools import ToolContext, execute_tool, tool_definitions

logger = logging.getLogger(__name__)

ENGINEER_TASK_ID = "T1"
ENGINEER_AGENT = AgentRef(role="engineer", instance=1)

SANDBOX_IMAGE_MISSING = (
    "The server is missing the sandbox image the project is built in. Ask whoever runs the "
    "server to build it, then start a new run."
)
SANDBOX_UNAVAILABLE = (
    "The server could not use its sandbox to build the project. Check that Docker is running "
    "on the server, then start a new run."
)
UNEXPECTED_FAILURE = (
    "Something went wrong on the server while building the project. Start a new run to try again."
)
NOTHING_BUILT = "The engineer finished without creating or changing any files."

# Runs in progress. The event loop keeps only weak references to tasks, so a run that
# nothing else refers to could be garbage collected mid-way.
_active_runs: set[asyncio.Task[None]] = set()


def start_run(run_id: str) -> None:
    """Schedules `execute_run` on the running event loop and keeps a reference to it."""
    task = asyncio.get_running_loop().create_task(execute_run(run_id), name=f"run-{run_id}")
    _active_runs.add(task)
    task.add_done_callback(_run_done)


def _run_done(task: asyncio.Task[None]) -> None:
    _active_runs.discard(task)
    if task.cancelled():
        # Only happens when the server shuts down; startup marks such runs as failed.
        logger.warning("%s was cancelled", task.get_name())
        return
    error = task.exception()
    if error is not None:
        # execute_run records every failure on the run itself; this means recording failed.
        logger.error("%s could not record its outcome", task.get_name(), exc_info=error)


async def execute_run(run_id: str) -> None:
    """Runs the project to its end and records the outcome on the run.

    Raises only when the outcome itself cannot be recorded (for example the database is
    gone) or when cancelled.
    """
    run = await asyncio.to_thread(runs.get_run, run_id)
    if run is None:
        raise runs.RunNotFoundError(run_id)
    cost = RunCost(budget_usd=run.settings.budget_usd)
    try:
        await _build(run, cost)
    except Exception as error:
        logger.exception("run %s failed", run_id)
        reason = failure_reason(error)
        await asyncio.to_thread(
            runs.update_run,
            run_id,
            status="failed",
            open_gate=None,
            cost_usd=cost.spent_usd,
            finished_at=utc_now(),
            failure_reason=reason,
        )
        await append_event(run_id, None, RunFailed(type="run_failed", reason=reason))
        return

    await asyncio.to_thread(
        runs.update_run,
        run_id,
        phase="done",
        status="succeeded",
        cost_usd=cost.spent_usd,
        finished_at=utc_now(),
    )
    await append_event(run_id, None, PhaseChanged(type="phase_changed", phase="done"))
    await append_event(run_id, None, RunFinished(type="run_finished", status="succeeded"))


def failure_reason(error: Exception) -> str:
    """What the user is told about a failed run. Details stay in the server log."""
    if isinstance(error, AgentError):
        return error.reason
    if isinstance(error, docker.errors.ImageNotFound):
        return SANDBOX_IMAGE_MISSING
    if isinstance(error, docker.errors.DockerException):
        return SANDBOX_UNAVAILABLE
    return UNEXPECTED_FAILURE


async def _build(run: Run, cost: RunCost) -> None:
    """Creates the sandbox, lets one Engineer build the idea, and commits the result.

    The container is removed afterwards in every case.
    """
    docker_client = await asyncio.to_thread(docker.from_env)
    try:
        sandbox = await asyncio.to_thread(Sandbox.create, docker_client, get_settings(), run.id)
        try:
            await _engineer_step(run, sandbox, cost)
        except BaseException:
            await _remove_after_failure(sandbox, run.id)
            raise
        await asyncio.to_thread(sandbox.remove)
    finally:
        docker_client.close()


async def _remove_after_failure(sandbox: Sandbox, run_id: str) -> None:
    """Removes the container of a run that is already failing.

    A removal error is logged rather than raised, so the user sees why the run failed, not
    that the cleanup after it failed too.
    """
    try:
        await asyncio.to_thread(sandbox.remove)
    except Exception:
        logger.exception("could not remove the sandbox container of run %s", run_id)


async def _engineer_step(run: Run, sandbox: Sandbox, cost: RunCost) -> None:
    await asyncio.to_thread(init_repo, sandbox)
    await _set_phase(run.id, "build")

    async def emit(agent: AgentRef, payload: EventPayload) -> None:
        await append_event(run.id, agent, payload)

    context = ToolContext(sandbox=sandbox, owned_files=None)

    async def run_tool(name: str, tool_input: dict[str, Any]) -> ToolOutput:
        return await execute_tool(name, tool_input, context)

    await emit(ENGINEER_AGENT, AgentStarted(type="agent_started", task_id=None))
    client: AsyncAnthropic = make_async_client()
    try:
        result = await run_agent(
            ENGINEER,
            ENGINEER_AGENT.instance,
            engineer_message(run),
            client=client,
            workspace_tools=tool_definitions(ENGINEER.tools),
            run_tool=run_tool,
            emit=emit,
            cost=cost,
        )
    finally:
        await client.close()
    await emit(ENGINEER_AGENT, AgentFinished(type="agent_finished", task_id=None))
    if not isinstance(result, TaskResult):
        raise TypeError(f"the engineer returned {type(result).__name__}, not TaskResult")

    message = commit_message(result)
    commit = await asyncio.to_thread(commit_step, sandbox, message)
    if commit is None:
        raise AgentError(NOTHING_BUILT)
    await emit(ENGINEER_AGENT, CommitCreated(type="commit_created", commit=commit, message=message))


async def _set_phase(run_id: str, phase: RunPhase) -> None:
    await asyncio.to_thread(runs.update_run, run_id, phase=phase)
    await append_event(run_id, None, PhaseChanged(type="phase_changed", phase=phase))


def engineer_message(run: Run) -> str:
    """The Engineer's first user message: the task and everything the user asked for."""
    parts = [
        f"Your task ID is {ENGINEER_TASK_ID}. Build the whole project described below in "
        "/workspace, which holds only an empty git repository so far.",
        f"<idea>\n{run.idea.strip()}\n</idea>",
    ]
    if run.constraints.strip():
        parts.append(
            "The user set these constraints; follow them:\n"
            f"<constraints>\n{run.constraints.strip()}\n</constraints>"
        )
    else:
        parts.append("The user set no constraints. Choose a stack that fits the idea.")
    return "\n\n".join(parts)


def commit_message(result: TaskResult) -> str:
    return f"Engineer: build the project\n\n{result.summary.strip()}"
