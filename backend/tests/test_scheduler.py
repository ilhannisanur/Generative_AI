import asyncio
import uuid
from collections.abc import Iterator

import docker
import pytest

from app.config import get_settings
from app.llm.cost import BudgetExceeded
from app.llm.errors import AgentError
from app.orchestrator.scheduler import normalize_path, ready_tasks, run_tasks
from app.sandbox.container import Sandbox, volume_name
from app.sandbox.workspace import changed_paths, init_repo
from app.schemas.artifacts import Task, TaskResult, TaskStatus
from app.tools import ToolContext

# How long a test task waits for another task's signal before the test fails.
WAIT_LIMIT_S = 30.0


def make_task(
    task_id: str,
    files: list[str],
    depends_on: list[str] | None = None,
    status: TaskStatus = "pending",
) -> Task:
    return Task(
        id=task_id,
        title=f"Build {task_id}",
        description="",
        owned_files=files,
        depends_on=depends_on or [],
        status=status,
        kind="build",
        source="design",
        iteration=0,
    )


def result_for(task: Task) -> TaskResult:
    return TaskResult(task_id=task.id, summary=f"did {task.id}", files_changed=[], notes="")


# --- pure logic ------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["a.py", "./a.py", "/workspace/a.py", "src/../a.py"])
def test_normalize_path(path: str) -> None:
    assert normalize_path(path) == "a.py"


def test_ready_tasks_needs_done_dependencies() -> None:
    tasks = [
        make_task("T1", ["a.py"], status="done"),
        make_task("T2", ["b.py"], ["T1"]),
        make_task("T3", ["c.py"], ["T2"]),
        make_task("T4", ["d.py"], status="in_progress"),
    ]
    assert [task.id for task in ready_tasks(tasks, running=[tasks[3]])] == ["T2"]


def test_ready_tasks_blocks_files_of_running_and_earlier_ready_tasks() -> None:
    running = make_task("T0", ["./shared.py"], status="in_progress")
    tasks = [
        running,
        make_task("T1", ["/workspace/shared.py"]),
        make_task("T2", ["x.py"]),
        make_task("T3", ["x.py", "y.py"]),
        make_task("T4", ["y.py"]),
    ]
    assert [task.id for task in ready_tasks(tasks, running=[running])] == ["T2", "T4"]


async def never_runs(task: Task, ctx: ToolContext) -> TaskResult:
    raise AssertionError(f"{task.id} must not start")


async def ignore_update(task: Task) -> None:
    return None


def unused_sandbox() -> Sandbox:
    """A Sandbox that is never used: these runs fail before any task starts."""
    return Sandbox.__new__(Sandbox)


def test_stuck_tasks_raise_a_readable_error() -> None:
    tasks = [make_task("T1", ["a.py"], ["T2"]), make_task("T2", ["b.py"], ["T1"])]
    with pytest.raises(AgentError) as error:
        asyncio.run(run_tasks(tasks, 2, unused_sandbox(), never_runs, ignore_update))
    assert error.value.reason == (
        "The build cannot continue: some tasks can never start because of their "
        'dependencies ("Build T1" waits for "Build T2"; "Build T2" waits for "Build T1").'
    )


def test_unknown_dependency_is_named() -> None:
    tasks = [make_task("T1", ["a.py"], ["T9"])]
    with pytest.raises(AgentError, match='"Build T1" depends on a task that is not in the plan'):
        asyncio.run(run_tasks(tasks, 2, unused_sandbox(), never_runs, ignore_update))


def test_nothing_pending_returns_no_results() -> None:
    tasks = [make_task("T1", ["a.py"], status="done")]
    assert asyncio.run(run_tasks(tasks, 1, unused_sandbox(), never_runs, ignore_update)) == []


def test_budget_stop_cancels_running_tasks_and_keeps_its_reason() -> None:
    budget = "The run stopped because it used its $1.00 budget (spent $1.02)."
    updates: list[tuple[str, TaskStatus]] = []
    cancelled: list[str] = []

    async def run_one(task: Task, ctx: ToolContext) -> TaskResult:
        try:
            if task.id == "T1":
                await asyncio.sleep(0.05)
                raise BudgetExceeded(budget)
            await asyncio.sleep(30)  # T2 would spend more if it were not cancelled
            raise AssertionError("T2 was not cancelled")
        except asyncio.CancelledError:
            cancelled.append(task.id)
            raise

    async def on_update(task: Task) -> None:
        updates.append((task.id, task.status))

    tasks = [make_task("T1", ["a.py"]), make_task("T2", ["b.py"]), make_task("T3", ["c.py"])]
    with pytest.raises(BudgetExceeded) as error:
        asyncio.run(run_tasks(tasks, 2, unused_sandbox(), run_one, on_update))
    assert error.value.reason == budget  # once, not wrapped in a task failure
    assert cancelled == ["T2"]
    assert ("T1", "failed") in updates
    assert not any(task_id == "T3" for task_id, _ in updates)


@pytest.mark.parametrize(
    ("tasks", "max_parallel"),
    [
        ([make_task("T1", ["a.py"])], 0),
        ([make_task("T1", ["a.py"]), make_task("T1", ["b.py"])], 1),
    ],
)
def test_invalid_arguments(tasks: list[Task], max_parallel: int) -> None:
    with pytest.raises(ValueError):
        asyncio.run(run_tasks(tasks, max_parallel, unused_sandbox(), never_runs, ignore_update))


# --- with a sandbox and git ------------------------------------------------------------


@pytest.fixture
def sandbox() -> Iterator[Sandbox]:
    client = docker.from_env()
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        init_repo(box)
        yield box
    finally:
        box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


class Recorder:
    """Plain coroutines for run_one and on_update that record what happened."""

    def __init__(
        self,
        delay: float = 0.3,
        fail: frozenset[str] = frozenset(),
        delays: dict[str, float] | None = None,
        waits_for: dict[str, str] | None = None,
        waits_for_writes_of: dict[str, str] | None = None,
    ) -> None:
        self.delay = delay
        self.delays = delays or {}
        # Task id -> id of a task whose final status must be reported before it finishes.
        self.waits_for = waits_for or {}
        # Task id -> id of a task whose files must be written before it finishes.
        self.waits_for_writes_of = waits_for_writes_of or {}
        self.ended: dict[str, asyncio.Event] = {}
        self.written: dict[str, asyncio.Event] = {}
        self.fail = fail
        self.active: set[str] = set()
        self.max_active = 0
        self.overlaps: list[frozenset[str]] = []
        self.started: list[str] = []
        self.finished: list[str] = []
        self.updates: list[tuple[str, str]] = []
        self.contexts: dict[str, ToolContext] = {}
        self.extra_writes: dict[str, str] = {}

    async def run_one(self, task: Task, ctx: ToolContext) -> TaskResult:
        self.contexts[task.id] = ctx
        self.started.append(task.id)
        self.active.add(task.id)
        self.max_active = max(self.max_active, len(self.active))
        self.overlaps.append(frozenset(self.active))
        try:
            files = [*task.owned_files]
            if task.id in self.extra_writes:
                files.append(self.extra_writes[task.id])
            command = " && ".join(f"echo {task.id} > {path}" for path in files)
            await asyncio.to_thread(ctx.sandbox.exec, command, 30, 4096)
            self.event(self.written, task.id).set()
            await asyncio.sleep(self.delays.get(task.id, self.delay))
            if task.id in self.waits_for_writes_of:
                other = self.waits_for_writes_of[task.id]
                await self.wait(self.written, other, f"{task.id} waited for the files of {other}")
            if task.id in self.waits_for:
                other = self.waits_for[task.id]
                await self.wait(self.ended, other, f"{task.id} waited for {other} to end")
            if task.id in self.fail:
                raise AgentError(f"{task.id} could not finish")
            return result_for(task)
        finally:
            self.active.discard(task.id)
            self.finished.append(task.id)

    async def on_update(self, task: Task) -> None:
        self.updates.append((task.id, task.status))
        if task.status in ("done", "failed"):
            self.event(self.ended, task.id).set()

    @staticmethod
    def event(events: dict[str, asyncio.Event], task_id: str) -> asyncio.Event:
        return events.setdefault(task_id, asyncio.Event())

    async def wait(self, events: dict[str, asyncio.Event], task_id: str, what: str) -> None:
        # A signal that never comes fails the test instead of hanging it.
        try:
            await asyncio.wait_for(self.event(events, task_id).wait(), WAIT_LIMIT_S)
        except TimeoutError:
            raise AssertionError(f"{what} for more than {WAIT_LIMIT_S:.0f} s") from None


def git_log(sandbox: Sandbox) -> list[str]:
    return sandbox.exec("git log --format=%s", 30, 65536).stdout.splitlines()


@pytest.mark.docker
def test_runs_at_most_max_parallel_tasks(sandbox: Sandbox) -> None:
    recorder = Recorder()
    tasks = [make_task(f"T{i}", [f"f{i}.py"]) for i in range(1, 5)]
    results = asyncio.run(run_tasks(tasks, 2, sandbox, recorder.run_one, recorder.on_update))
    assert recorder.max_active == 2
    assert [result.task_id for result in results] == ["T1", "T2", "T3", "T4"]
    for task_id in ("T1", "T2", "T3", "T4"):
        assert [s for t, s in recorder.updates if t == task_id] == ["in_progress", "done"]
        assert recorder.contexts[task_id].owned_files == frozenset([f"f{task_id[1]}.py"])
    # A commit takes every change, so files of tasks still running can land in an
    # earlier task's commit and leave a later commit empty (and skipped).
    task_commits = git_log(sandbox)[:-1]
    assert task_commits
    assert set(task_commits) <= {f"T{i}: Build T{i}" for i in range(1, 5)}
    assert len(set(task_commits)) == len(task_commits)
    assert changed_paths(sandbox) == []


@pytest.mark.docker
def test_tasks_sharing_a_file_never_run_together(sandbox: Sandbox) -> None:
    recorder = Recorder()
    tasks = [
        make_task("T1", ["shared.py", "a.py"]),
        make_task("T2", ["./shared.py", "b.py"]),
        make_task("T3", ["c.py"]),
    ]
    asyncio.run(run_tasks(tasks, 3, sandbox, recorder.run_one, recorder.on_update))
    assert recorder.started[:2] == ["T1", "T3"]
    assert all(not {"T1", "T2"} <= active for active in recorder.overlaps)
    assert recorder.max_active == 2


@pytest.mark.docker
def test_dependencies_run_in_order(sandbox: Sandbox) -> None:
    recorder = Recorder(delay=0.1)
    tasks = [
        make_task("T3", ["c.py"], ["T1", "T2"]),
        make_task("T2", ["b.py"], ["T1"]),
        make_task("T1", ["a.py"]),
    ]
    results = asyncio.run(run_tasks(tasks, 3, sandbox, recorder.run_one, recorder.on_update))
    assert recorder.started == ["T1", "T2", "T3"]
    assert recorder.max_active == 1
    assert [result.task_id for result in results] == ["T3", "T2", "T1"]
    assert git_log(sandbox)[:3] == ["T3: Build T3", "T2: Build T2", "T1: Build T1"]


@pytest.mark.docker
def test_already_done_tasks_count_as_dependencies(sandbox: Sandbox) -> None:
    recorder = Recorder(delay=0)
    tasks = [make_task("T1", ["a.py"], status="done"), make_task("T2", ["b.py"], ["T1"])]
    results = asyncio.run(run_tasks(tasks, 1, sandbox, recorder.run_one, recorder.on_update))
    assert [result.task_id for result in results] == ["T2"]


@pytest.mark.docker
def test_failed_task_fails_the_phase_after_running_tasks_finish(sandbox: Sandbox) -> None:
    # T2 finishes only after T1 has failed, so T4 must never start.
    recorder = Recorder(fail=frozenset({"T1"}), waits_for={"T2": "T1"})
    tasks = [
        make_task("T1", ["a.py"]),
        make_task("T2", ["b.py"]),
        make_task("T3", ["c.py"], ["T1"]),
        make_task("T4", ["d.py"]),
    ]
    with pytest.raises(AgentError) as error:
        asyncio.run(run_tasks(tasks, 2, sandbox, recorder.run_one, recorder.on_update))
    assert error.value.reason == 'The task "Build T1" failed: T1 could not finish'
    assert recorder.started == ["T1", "T2"]
    assert ("T1", "failed") in recorder.updates
    assert ("T2", "done") in recorder.updates
    assert not any(task_id in ("T3", "T4") for task_id, _ in recorder.updates)
    assert "T2: Build T2" in git_log(sandbox)


@pytest.mark.docker
def test_writes_outside_owned_files_fail_the_task(sandbox: Sandbox) -> None:
    recorder = Recorder(delay=0)
    recorder.extra_writes["T1"] = "sneaky.py"
    tasks = [make_task("T1", ["a.py"])]
    with pytest.raises(AgentError) as error:
        asyncio.run(run_tasks(tasks, 1, sandbox, recorder.run_one, recorder.on_update))
    assert error.value.reason == (
        'The task "Build T1" failed: it changed files it does not own: sneaky.py.'
    )
    assert recorder.updates == [("T1", "in_progress"), ("T1", "failed")]


@pytest.mark.docker
def test_files_of_a_running_task_are_not_a_violation(sandbox: Sandbox) -> None:
    # T1 finishes only after T2 has written b.py, and T2 only after T1 is done, so b.py
    # is in the workspace while T1 is checked.
    recorder = Recorder(delay=0, waits_for={"T2": "T1"}, waits_for_writes_of={"T1": "T2"})
    tasks = [make_task("T1", ["a.py"]), make_task("T2", ["b.py"])]
    results = asyncio.run(run_tasks(tasks, 2, sandbox, recorder.run_one, recorder.on_update))
    assert [result.task_id for result in results] == ["T1", "T2"]
    assert recorder.finished == ["T1", "T2"]
