"""The BUILD phase scheduler: runs tasks as a DAG with parallel Engineers.

A task is ready when it is pending, every task it depends on is done, and none of its
owned files is owned by a running task. Up to `max_parallel` tasks run at once. Each one
gets a ToolContext limited to its own files. When it finishes, the workspace's uncommitted
changes are checked for writes outside the files it, a still-running task or a failed task
owns (the write tools enforce ownership, but `run_command` cannot), and then committed. The check
and the commit run under one lock, because git commits must not run concurrently.

Failure reasons reach the user, so they name tasks by title, never by id.
"""

from __future__ import annotations

import asyncio
import posixpath
from collections.abc import Awaitable, Callable

from app.llm.cost import BudgetExceeded
from app.llm.errors import AgentError
from app.sandbox.container import WORKSPACE, Sandbox
from app.sandbox.workspace import changed_paths, commit_step
from app.schemas.artifacts import Task, TaskResult, TaskStatus
from app.tools import ToolContext

RunOne = Callable[[Task, ToolContext], Awaitable[TaskResult]]
OnUpdate = Callable[[Task], Awaitable[None]]


def normalize_path(path: str) -> str:
    """Workspace-relative form of a path: `./a.py`, `a.py` and `/workspace/a.py` are equal."""
    absolute = posixpath.normpath(posixpath.join(WORKSPACE, path))
    return posixpath.relpath(absolute, WORKSPACE)


def owned_paths(task: Task) -> frozenset[str]:
    return frozenset(normalize_path(path) for path in task.owned_files)


def ready_tasks(tasks: list[Task], running: list[Task]) -> list[Task]:
    """Pending tasks, in list order, whose dependencies are done and whose files are free.

    A task picked here also blocks later tasks in the list that share one of its files.
    """
    done = {task.id for task in tasks if task.status == "done"}
    busy = set().union(*(owned_paths(task) for task in running))
    ready = []
    for task in tasks:
        if task.status != "pending" or not set(task.depends_on) <= done:
            continue
        files = owned_paths(task)
        if files & busy:
            continue
        ready.append(task)
        busy |= files
    return ready


def _named(title: str) -> str:
    return f'"{title}"'


def _stuck_reason(tasks: list[Task]) -> str:
    by_id = {task.id: task for task in tasks}
    parts = []
    for task in tasks:
        if task.status != "pending":
            continue
        if any(dep not in by_id for dep in task.depends_on):
            parts.append(f"{_named(task.title)} depends on a task that is not in the plan")
        else:
            waiting = [
                _named(by_id[dep].title) for dep in task.depends_on if by_id[dep].status != "done"
            ]
            parts.append(f"{_named(task.title)} waits for {', '.join(waiting)}")
    return (
        "The build cannot continue: some tasks can never start because of their "
        f"dependencies ({'; '.join(parts)})."
    )


async def run_tasks(
    tasks: list[Task],
    max_parallel: int,
    sandbox: Sandbox,
    run_one: RunOne,
    on_update: OnUpdate,
) -> list[TaskResult]:
    """Run every pending task in `tasks` and return their results in list order.

    Tasks that are already done count as finished dependencies. `run_one` runs one
    Engineer step; `on_update` gets every status change. When a task fails, no new task
    starts, the running ones finish and are committed, and an AgentError naming the
    failed tasks is raised. A budget stop instead cancels the running tasks at once and is
    raised as it is. Pending tasks that can never start also raise an AgentError.
    """
    if max_parallel < 1:
        raise ValueError("max_parallel must be at least 1")
    ids = [task.id for task in tasks]
    if len(set(ids)) != len(ids):
        raise ValueError(f"Task ids are not unique: {ids}")

    current = {task.id: task for task in tasks}
    results: dict[str, TaskResult] = {}
    failures: list[str] = []
    running: dict[str, asyncio.Task[None]] = {}
    commit_lock = asyncio.Lock()

    async def set_status(task_id: str, status: TaskStatus) -> None:
        current[task_id] = current[task_id].model_copy(update={"status": status})
        await on_update(current[task_id])

    async def finish(task: Task, result: TaskResult) -> None:
        async with commit_lock:
            changed = await asyncio.to_thread(changed_paths, sandbox)
            # Read the statuses only now: a task may have started during the git call.
            allowed = owned_paths(task).union(
                *(
                    owned_paths(other)
                    for other in current.values()
                    if other.status in ("in_progress", "failed")
                )
            )
            outside = [path for path in changed if path not in allowed]
            if outside:
                raise AgentError(f"it changed files it does not own: {', '.join(outside)}.")
            await asyncio.to_thread(
                commit_step, sandbox, f"{task.id}: {task.title}\n\n{result.summary.strip()}"
            )

    async def run(task: Task) -> None:
        try:
            context = ToolContext(sandbox=sandbox, owned_files=frozenset(task.owned_files))
            result = await run_one(task, context)
            await finish(task, result)
        except BudgetExceeded:
            await set_status(task.id, "failed")
            raise  # ends the phase: the loop below re-raises it and cancels the others
        except AgentError as error:
            failures.append(f"The task {_named(task.title)} failed: {error.reason}")
            await set_status(task.id, "failed")
            return
        results[task.id] = result
        await set_status(task.id, "done")

    try:
        while True:
            if not failures:
                tasks_now = [current[task_id] for task_id in ids]
                running_tasks = [current[task_id] for task_id in running]
                for task in ready_tasks(tasks_now, running_tasks)[: max_parallel - len(running)]:
                    await set_status(task.id, "in_progress")
                    running[task.id] = asyncio.create_task(run(current[task.id]))
            if not running:
                break
            finished, _ = await asyncio.wait(running.values(), return_when=asyncio.FIRST_COMPLETED)
            for task_id in [key for key, value in running.items() if value in finished]:
                running.pop(task_id).result()  # re-raises unexpected errors
    finally:
        for leftover in running.values():
            leftover.cancel()
        if running:
            await asyncio.gather(*running.values(), return_exceptions=True)

    if failures:
        raise AgentError(" ".join(failures))
    if any(current[task_id].status == "pending" for task_id in ids):
        raise AgentError(_stuck_reason([current[task_id] for task_id in ids]))
    return [results[task_id] for task_id in ids if task_id in results]
