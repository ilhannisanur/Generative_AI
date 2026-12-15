"""Runs a project through SPEC → DESIGN → BUILD ⇄ TEST ⇄ REVIEW → DONE.

A run is one asyncio task on the API's event loop. The phases and their order are
deterministic code (`decisions.py` decides what comes next); the agents only produce the
artifacts and the code. Every transition is persisted on the run and recorded as an event.

The user takes part through three calls the API makes: `submit_answers` for the PM's
questions, `resolve_gate` for the spec, design and final gates, and `cancel_run`.

`execute_run` takes the team that does the work: the full team, the team without the
Reviewer, or a single agent. The API always runs the full team; the other two are the
ablations the evaluation compares (ARCHITECTURE § Evaluation).

Every outcome ends with exactly one final event: `run_finished` when the user accepts the
result or cancels, `run_failed` with a readable reason otherwise. The sandbox container is
removed in every outcome; its volume is kept so the workspace can still be browsed.
"""

import asyncio
import bisect
import logging
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import docker
from anthropic import AsyncAnthropic
from pydantic import BaseModel

from app.agents.checks import check_design, check_spec
from app.agents.roles import (
    ARCHITECT,
    ASK_USER_TOOL,
    ENGINEER,
    PM,
    QA,
    REVIEWER,
    SINGLE_AGENT,
    Role,
)
from app.config import get_settings
from app.llm.client import make_async_client
from app.llm.cost import RunCost
from app.llm.errors import AgentError
from app.llm.loop import ToolOutput, run_agent
from app.orchestrator.decisions import (
    failing_tests,
    fix_tasks_from_report,
    fix_tasks_from_review,
    ground_truth_report,
    iteration_cap_reason,
    next_phase,
    requested_changes,
    tasks_from_design,
)
from app.orchestrator.messages import (
    architect_message,
    engineer_message,
    pm_message,
    qa_message,
    reviewer_message,
    single_agent_message,
)
from app.orchestrator.scheduler import run_tasks
from app.sandbox.container import Sandbox
from app.sandbox.testrun import run_tests
from app.sandbox.workspace import commit_step, diff_since, init_repo
from app.schemas.artifacts import Design, Review, Spec, Task, TaskResult, TestReport
from app.schemas.events import (
    AgentFinished,
    AgentRef,
    AgentStarted,
    CommitCreated,
    EventPayload,
    GateOpened,
    GateResolved,
    PhaseChanged,
    QuestionsAnswered,
    QuestionsAsked,
    RunFailed,
    RunFinished,
    TaskUpdated,
    TestReportSubmitted,
    Usage,
)
from app.schemas.run import (
    Answer,
    AnswersRequest,
    ApprovalRequest,
    ClarifyingQuestion,
    DesignApproval,
    GateKind,
    Run,
    RunPhase,
    SpecApproval,
)
from app.store import runs
from app.store.events import append_event
from app.store.tables import utc_now
from app.tools import ToolContext, execute_tool, tool_definitions

logger = logging.getLogger(__name__)

# The orchestrator's own run of the Design's test command.
TEST_TIMEOUT_S = 300
# The cumulative diff the Reviewer gets in its first message.
REVIEW_DIFF_LIMIT_BYTES = 48 * 1024
GIT_TIMEOUT_S = 60
# Far more than the commit messages of one step; a longer log fails loudly.
COMMIT_LOG_LIMIT_BYTES = 256 * 1024
QA_COMMIT_MESSAGE = "QA: tests for the acceptance criteria"
# A finished project with this file at the workspace root is served for the preview.
PREVIEW_PAGE = "index.html"

# Who does the work. "full" is the PM, Architect, Engineers, QA and Reviewer; "no_reviewer"
# is the same team without the Reviewer; "single_agent" is one agent with every workspace
# tool and no other role.
Team = Literal["full", "no_reviewer", "single_agent"]

# The single agent's one task: the whole idea. It owns no listed files because it may
# write any file in the workspace.
SINGLE_AGENT_TASK = Task(
    id="T1",
    title="Build and test the project",
    description=(
        "Build the whole project the idea describes, with automated tests for every "
        "requirement, and run them."
    ),
    owned_files=[],
    depends_on=[],
    status="pending",
    kind="build",
    source="design",
    iteration=0,
)

GATE_NAMES: dict[GateKind, str] = {
    "spec": "specification",
    "design": "design",
    "final": "finished project",
}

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
RUN_OVER = "This run has already ended."
NO_QUESTIONS = "This run is not waiting for answers to questions."
NO_GATE = "This run is not waiting for your approval."


class RunConflictError(Exception):
    """The run is not in a state that allows the request. The message is readable."""


class InvalidRequestError(ValueError):
    """The request does not fit the run, for example an edited spec with problems or an
    answer to a question that was not asked. The message is readable."""


class RunStoppedError(Exception):
    """A stop condition ended the run, such as the iteration cap. `reason` is readable."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class _Control:
    """What the API can reach of a run in progress: its task and what it waits for."""

    task: asyncio.Task[None] | None = None
    questions: list[ClarifyingQuestion] | None = None
    answers: asyncio.Future[list[Answer]] | None = None
    gate: GateKind | None = None
    approval: asyncio.Future[ApprovalRequest] | None = None
    cancel_requested: bool = False


# Runs in progress in this process. The event loop keeps only weak references to tasks, so
# this also keeps a running run from being garbage collected.
_runs: dict[str, _Control] = {}

# Runs whose acceptance or cancellation after a restart is being recorded, so a second
# request conflicts instead of recording the outcome twice.
_settling: set[str] = set()


# --- the API's entry points ----------------------------------------------------------------


def start_run(run_id: str) -> None:
    """Schedules `execute_run` on the running event loop and keeps a reference to it."""
    control = _Control()
    _runs[run_id] = control
    control.task = asyncio.get_running_loop().create_task(execute_run(run_id), name=f"run-{run_id}")
    control.task.add_done_callback(lambda task: _run_done(run_id, control, task))


def _run_done(run_id: str, control: _Control, task: asyncio.Task[None]) -> None:
    if _runs.get(run_id) is control:
        del _runs[run_id]
    if task.cancelled():
        # Only happens when the server shuts down; startup marks such runs as failed.
        logger.warning("%s was cancelled", task.get_name())
        return
    error = task.exception()
    if error is not None:
        # execute_run records every failure on the run itself; this means recording failed.
        logger.error("%s could not record its outcome", task.get_name(), exc_info=error)


async def submit_answers(run_id: str, body: AnswersRequest) -> Run:
    """Answers the PM's pending questions and lets the run continue.

    Raises RunConflictError when no questions are pending, and InvalidRequestError when an
    answer is for a question that was not asked or a question is answered twice.
    """
    control = _runs.get(run_id)
    if control is None or control.questions is None or control.answers is None:
        await _require_run(run_id)
        raise RunConflictError(NO_QUESTIONS)
    asked = {question.id for question in control.questions}
    ids = [answer.question_id for answer in body.answers]
    unknown = sorted(set(ids) - asked)
    if unknown:
        raise InvalidRequestError("Some answers are for questions that were not asked.")
    if len(set(ids)) != len(ids):
        raise InvalidRequestError("Each question can be answered only once.")

    future = control.answers
    control.questions = None  # claimed before any await, so a second call conflicts
    run = await asyncio.to_thread(runs.update_run, run_id, status="running")
    await append_event(run_id, None, QuestionsAnswered(type="questions_answered"))
    if not future.done():
        future.set_result(body.answers)
    return run


async def resolve_gate(run_id: str, approval: ApprovalRequest) -> Run:
    """Approves the open gate, with the user's edited spec or design if they gave one.

    Raises RunConflictError when that gate is not open, and InvalidRequestError when an
    edited spec or design has problems; the message lists them.
    """
    control = _runs.get(run_id)
    if control is None:
        return await _settle_after_restart(run_id, approval)
    if control.gate is None or control.approval is None:
        await _require_run(run_id)
        raise RunConflictError(NO_GATE)
    if approval.gate != control.gate:
        raise RunConflictError(_wrong_gate(control.gate, approval.gate))
    edited: Spec | Design | None = None
    problem: str | None = None
    if isinstance(approval, SpecApproval) and approval.edited_spec is not None:
        edited = approval.edited_spec
        problem = check_spec(edited)
    elif isinstance(approval, DesignApproval) and approval.edited_design is not None:
        edited = approval.edited_design
        problem = check_design(edited)
    if problem is not None:
        raise InvalidRequestError(f"The edited {GATE_NAMES[approval.gate]} has problems. {problem}")

    gate, future = control.gate, control.approval
    control.gate = None  # claimed before any await, so a second call conflicts
    if edited is not None:
        await asyncio.to_thread(runs.save_artifact, run_id, edited)
    run = await asyncio.to_thread(runs.update_run, run_id, status="running", open_gate=None)
    await append_event(
        run_id, None, GateResolved(type="gate_resolved", gate=gate, edited=edited is not None)
    )
    if not future.done():
        future.set_result(approval)
    return run


async def cancel_run(run_id: str) -> Run:
    """Stops the run's agents, removes its container and marks it cancelled.

    Returns once the run is recorded as cancelled. Raises RunConflictError when the run is
    already over.
    """
    control = _runs.get(run_id)
    if control is None:
        return await _settle_after_restart(run_id, None)
    if control.task is None or control.task.done():
        await _require_run(run_id)
        raise RunConflictError(RUN_OVER)
    task = control.task
    if not control.cancel_requested:
        control.cancel_requested = True
        task.cancel()
    # Waits without raising the task's outcome; the run records it itself.
    await asyncio.wait({task})
    run = await _require_run(run_id)
    if run.status in runs.ACTIVE_STATUSES:
        # Cancelled before it started, so execute_run never ran to record it.
        await _record_cancelled(run_id, cost_usd=None)
        run = await _require_run(run_id)
    return run


def _wrong_gate(open_gate: GateKind, requested: GateKind) -> str:
    return (
        f"This run is waiting for your approval of the {GATE_NAMES[open_gate]}, not of the "
        f"{GATE_NAMES[requested]}."
    )


async def _settle_after_restart(run_id: str, approval: ApprovalRequest | None) -> Run:
    """Accepts (with `approval`) or cancels (without) a run that has no orchestrator task.

    That is only allowed for a run waiting at the final gate: after a server restart its
    work is done, and only the user's answer is missing. Any other run without a task
    has ended or is not running in this server, so the request conflicts.
    """
    over = NO_GATE if approval is not None else RUN_OVER
    if run_id in _settling:
        await _require_run(run_id)
        raise RunConflictError(over)
    _settling.add(run_id)  # claimed before any await, so a second call conflicts
    try:
        run = await _require_run(run_id)
        if run.status != "waiting_for_user" or run.open_gate != "final":
            raise RunConflictError(over)
        if approval is None:
            await _record_cancelled(run_id, cost_usd=None)
        elif approval.gate != "final":
            raise RunConflictError(_wrong_gate("final", approval.gate))
        else:
            await asyncio.to_thread(
                runs.update_run,
                run_id,
                status="succeeded",
                open_gate=None,
                finished_at=utc_now(),
            )
            await append_event(
                run_id, None, GateResolved(type="gate_resolved", gate="final", edited=False)
            )
            await append_event(run_id, None, RunFinished(type="run_finished", status="succeeded"))
        return await _require_run(run_id)
    finally:
        _settling.discard(run_id)


async def _require_run(run_id: str) -> Run:
    run = await asyncio.to_thread(runs.get_run, run_id)
    if run is None:
        raise runs.RunNotFoundError(run_id)
    return run


# --- the run ---------------------------------------------------------------------------------


async def execute_run(run_id: str, team: Team = "full") -> None:
    """Runs the project to its end with `team` and records the outcome on the run.

    Raises only when the outcome itself cannot be recorded (for example the database is
    gone), or when cancelled by anything other than `cancel_run`.
    """
    control = _runs.setdefault(run_id, _Control())
    try:
        run = await _require_run(run_id)
        cost = RunCost(budget_usd=run.settings.budget_usd)
        try:
            await _execute(run, control, cost, team)
        except asyncio.CancelledError:
            if not control.cancel_requested:
                raise
            current = asyncio.current_task()
            if current is not None:
                current.uncancel()
            await _record_cancelled(run_id, cost_usd=cost.spent_usd)
            return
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
            status="succeeded",
            open_gate=None,
            cost_usd=cost.spent_usd,
            finished_at=utc_now(),
        )
        await append_event(run_id, None, RunFinished(type="run_finished", status="succeeded"))
    finally:
        if _runs.get(run_id) is control:
            del _runs[run_id]


def failure_reason(error: Exception) -> str:
    """What the user is told about a failed run. Details stay in the server log."""
    if isinstance(error, AgentError | RunStoppedError):
        return error.reason
    if isinstance(error, docker.errors.ImageNotFound):
        return SANDBOX_IMAGE_MISSING
    if isinstance(error, docker.errors.DockerException):
        return SANDBOX_UNAVAILABLE
    return UNEXPECTED_FAILURE


async def _record_cancelled(run_id: str, cost_usd: float | None) -> None:
    changes: dict[str, Any] = {"status": "cancelled", "open_gate": None, "finished_at": utc_now()}
    if cost_usd is not None:
        changes["cost_usd"] = cost_usd
    await asyncio.to_thread(lambda: runs.update_run(run_id, **changes))
    await append_event(run_id, None, RunFinished(type="run_finished", status="cancelled"))


async def _execute(run: Run, control: _Control, cost: RunCost, team: Team) -> None:
    """Creates the sandbox, runs every phase, then waits for the user to accept the finished
    project. The container stays until then, so a web page the team built can be previewed;
    it is removed once the user accepts, and in every other outcome.
    """
    docker_client = await asyncio.to_thread(docker.from_env)
    client = make_async_client()
    try:
        sandbox = await asyncio.to_thread(Sandbox.create, docker_client, get_settings(), run.id)
        execution = _Execution(run, control, cost, sandbox, client, team)
        try:
            await execution.phases()
            if await asyncio.to_thread(has_web_page, sandbox):
                await asyncio.to_thread(sandbox.start_preview)
            await execution.open_gate("final")
        except BaseException:
            await _remove_after_failure(sandbox, run.id)
            raise
        # The workspace stays browsable without the container.
        await asyncio.to_thread(sandbox.remove)
    finally:
        await client.close()
        docker_client.close()


def has_web_page(sandbox: Sandbox) -> bool:
    """Whether the workspace root has an index.html, the page the preview shows."""
    result = sandbox.exec(f"test -f {PREVIEW_PAGE}", GIT_TIMEOUT_S, 1024)
    if result.exit_code not in (0, 1):
        raise RuntimeError(
            f"Could not check the workspace for {PREVIEW_PAGE} (exit code {result.exit_code}): "
            f"{result.stderr.strip()[:500]}"
        )
    return result.exit_code == 0


async def _remove_after_failure(sandbox: Sandbox, run_id: str) -> None:
    """Removes the container of a run that is already failing or being cancelled.

    A removal error is logged rather than raised, so the user sees why the run ended, not
    that the cleanup after it failed too.
    """
    try:
        await asyncio.to_thread(sandbox.remove)
    except Exception:
        logger.exception("could not remove the sandbox container of run %s", run_id)


@dataclass
class _Execution:
    """The state of one run while its phases execute."""

    run: Run
    control: _Control
    cost: RunCost
    sandbox: Sandbox
    client: AsyncAnthropic
    team: Team
    last_commit: str = ""
    commit_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    free_engineers: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.free_engineers = list(range(1, self.run.settings.max_parallel_engineers + 1))

    @property
    def run_id(self) -> str:
        return self.run.id

    async def phases(self) -> None:
        base_commit = await asyncio.to_thread(init_repo, self.sandbox)
        self.last_commit = base_commit
        if self.team == "single_agent":
            await self.single_agent_phases()
        else:
            await self.team_phases(base_commit)
        await self.set_phase("done")

    async def team_phases(self, base_commit: str) -> None:
        """SPEC, DESIGN, then BUILD, TEST and REVIEW until the tests pass and the review
        approves. Without a Reviewer, passing tests end the run."""
        settings = self.run.settings
        await self.set_phase("spec")
        spec = await self.produce(PM, pm_message(self.run), Spec, ask_user=self.ask_user)
        await asyncio.to_thread(runs.save_artifact, self.run_id, spec)
        if not settings.auto_approve:
            approval = await self.open_gate("spec")
            if isinstance(approval, SpecApproval) and approval.edited_spec is not None:
                spec = approval.edited_spec

        await self.set_phase(next_phase("spec"))
        design = await self.produce(ARCHITECT, architect_message(spec), Design)
        await asyncio.to_thread(runs.save_artifact, self.run_id, design)
        if not settings.auto_approve:
            approval = await self.open_gate("design")
            if isinstance(approval, DesignApproval) and approval.edited_design is not None:
                design = approval.edited_design

        tasks = tasks_from_design(design)
        for task in tasks:
            await self.save_task(task)

        iteration = 0
        phase = next_phase("design")
        while phase != "done":
            await self.set_phase(phase)
            tasks = await self.build(tasks, spec, design)

            phase = next_phase("build")
            await self.set_phase(phase)
            report = await self.test(spec, design, tasks)
            phase = next_phase("test", tests_passed=report.failed == 0)
            if phase == "review" and self.team == "no_reviewer":
                break
            if phase == "build":
                still_failing = failing_tests(report)
                fixes = fix_tasks_from_report(report, tasks, iteration + 1)
            else:
                await self.set_phase(phase)
                review = await self.review(spec, design, base_commit)
                phase = next_phase("review", approved=review.verdict == "approve")
                if phase == "done":
                    break
                still_failing = requested_changes(review)
                fixes = fix_tasks_from_review(review, tasks, iteration + 1)

            reason = iteration_cap_reason(iteration + 1, settings.max_iterations, still_failing)
            if reason is not None:
                raise RunStoppedError(reason)
            iteration += 1
            for task in fixes:
                await self.save_task(task)
            tasks = [*tasks, *fixes]

    async def single_agent_phases(self) -> None:
        """BUILD and TEST until the tests pass: the single agent builds and tests the whole
        idea, then the run goes by its own run of the agent's test command. Failing tests
        become a fix task for the same agent, within the same iteration cap as the team."""
        build_task = SINGLE_AGENT_TASK
        task = build_task
        await self.save_task(task)
        iteration = 0
        while True:
            await self.set_phase("build")
            own_report = await self.single_agent_step(task)
            await self.set_phase("test")
            report = await self.check_tests(own_report.command, own_report, [build_task])
            if report.failed == 0:
                return
            reason = iteration_cap_reason(
                iteration + 1, self.run.settings.max_iterations, failing_tests(report)
            )
            if reason is not None:
                raise RunStoppedError(reason)
            iteration += 1
            # Every failure belongs to the one build task, so this is a single fix task.
            (task,) = fix_tasks_from_report(report, [build_task], iteration)
            await self.save_task(task)

    # --- steps -------------------------------------------------------------------------------

    async def build(self, tasks: list[Task], spec: Spec, design: Design) -> list[Task]:
        """Runs every pending task through the scheduler; returns the tasks as they ended."""
        # Checked here too, so a spent budget stops the run with its own reason rather than
        # as the failure of the first task the scheduler starts.
        self.cost.check_budget()
        current = {task.id: task for task in tasks}

        async def on_update(task: Task) -> None:
            current[task.id] = task
            await self.save_task(task)
            if task.status == "done":
                await self.emit_new_commits()

        async def run_one(task: Task, context: ToolContext) -> TaskResult:
            instance = self.free_engineers.pop(0)
            try:
                return await self.produce(
                    ENGINEER,
                    engineer_message(task, spec, design),
                    TaskResult,
                    instance=instance,
                    context=context,
                    task_id=task.id,
                )
            finally:
                bisect.insort(self.free_engineers, instance)

        await run_tasks(
            tasks, self.run.settings.max_parallel_engineers, self.sandbox, run_one, on_update
        )
        return [current[task.id] for task in tasks]

    async def single_agent_step(self, task: Task) -> TestReport:
        """The single agent works on `task` with no limit on the files it writes; its work
        is committed as one step. Returns the agent's own test report."""
        await self.save_task(task.model_copy(update={"status": "in_progress"}))
        try:
            own_report = await self.produce(
                SINGLE_AGENT,
                single_agent_message(self.run, task),
                TestReport,
                task_id=task.id,
            )
        except AgentError:
            await self.save_task(task.model_copy(update={"status": "failed"}))
            raise
        await asyncio.to_thread(commit_step, self.sandbox, f"{task.id}: {task.title}")
        await self.emit_new_commits()
        await self.save_task(task.model_copy(update={"status": "done"}))
        return own_report

    async def test(self, spec: Spec, design: Design, tasks: list[Task]) -> TestReport:
        """QA writes and runs the tests; the run then goes by its own run of the test command,
        so a wrong report from QA cannot end the run."""
        qa_report = await self.produce(QA, qa_message(spec, design, tasks), TestReport)
        await asyncio.to_thread(commit_step, self.sandbox, QA_COMMIT_MESSAGE)
        await self.emit_new_commits()
        return await self.check_tests(design.test_command, qa_report, tasks)

    async def check_tests(
        self, command: str, agent_report: TestReport, tasks: list[Task]
    ) -> TestReport:
        """Runs `command` in the sandbox and records the report the run goes by. The agent's
        own report only says which tasks each failure belongs to."""
        test_run = await asyncio.to_thread(run_tests, self.sandbox, command, TEST_TIMEOUT_S)
        report = ground_truth_report(test_run, agent_report, tasks)
        await asyncio.to_thread(runs.save_artifact, self.run_id, report)
        await self.emit(None, TestReportSubmitted(type="test_report_submitted", report=report))
        return report

    async def review(self, spec: Spec, design: Design, base_commit: str) -> Review:
        diff = await asyncio.to_thread(
            diff_since, self.sandbox, base_commit, REVIEW_DIFF_LIMIT_BYTES
        )
        review = await self.produce(REVIEWER, reviewer_message(spec, design, diff), Review)
        await asyncio.to_thread(runs.save_artifact, self.run_id, review)
        return review

    async def produce[M: BaseModel](
        self,
        role: Role,
        message: str,
        deliverable: type[M],
        *,
        instance: int = 1,
        context: ToolContext | None = None,
        task_id: str | None = None,
        ask_user: Callable[[list[ClarifyingQuestion]], Awaitable[list[Answer]]] | None = None,
    ) -> M:
        """Runs one agent step and returns its deliverable."""
        # The budget may be used up by an earlier step; no new step starts then.
        self.cost.check_budget()
        agent = AgentRef(role=role.name, instance=instance)
        tool_context = context or ToolContext(sandbox=self.sandbox, owned_files=None)

        async def run_tool(name: str, tool_input: dict[str, Any]) -> ToolOutput:
            return await execute_tool(name, tool_input, tool_context)

        await self.emit(agent, AgentStarted(type="agent_started", task_id=task_id))
        result = await run_agent(
            role,
            instance,
            message,
            client=self.client,
            workspace_tools=tool_definitions(
                [name for name in role.tools if name != ASK_USER_TOOL]
            ),
            run_tool=run_tool,
            emit=self.emit,
            cost=self.cost,
            ask_user=ask_user,
        )
        await self.emit(agent, AgentFinished(type="agent_finished", task_id=task_id))
        if not isinstance(result, deliverable):
            raise TypeError(
                f"{role.name} returned {type(result).__name__}, not {deliverable.__name__}"
            )
        return result

    # --- waiting for the user ----------------------------------------------------------------

    async def ask_user(self, questions: list[ClarifyingQuestion]) -> list[Answer]:
        future: asyncio.Future[list[Answer]] = asyncio.get_running_loop().create_future()
        self.control.questions = questions
        self.control.answers = future
        try:
            await asyncio.to_thread(runs.update_run, self.run_id, status="waiting_for_user")
            await self.emit(
                AgentRef(role="pm", instance=1),
                QuestionsAsked(type="questions_asked", questions=questions),
            )
            return await future
        finally:
            self.control.questions = None
            self.control.answers = None

    async def open_gate(self, gate: GateKind) -> ApprovalRequest:
        future: asyncio.Future[ApprovalRequest] = asyncio.get_running_loop().create_future()
        self.control.gate = gate
        self.control.approval = future
        try:
            await asyncio.to_thread(
                runs.update_run, self.run_id, status="waiting_for_user", open_gate=gate
            )
            await self.emit(None, GateOpened(type="gate_opened", gate=gate))
            return await future
        finally:
            self.control.gate = None
            self.control.approval = None

    # --- records -----------------------------------------------------------------------------

    async def emit(self, agent: AgentRef | None, payload: EventPayload) -> None:
        await append_event(self.run_id, agent, payload)
        if isinstance(payload, Usage):
            await asyncio.to_thread(runs.update_run, self.run_id, cost_usd=payload.run_cost_usd)

    async def set_phase(self, phase: RunPhase) -> None:
        await asyncio.to_thread(runs.update_run, self.run_id, phase=phase)
        await self.emit(None, PhaseChanged(type="phase_changed", phase=phase))

    async def save_task(self, task: Task) -> None:
        await asyncio.to_thread(runs.save_task, self.run_id, task)
        await self.emit(None, TaskUpdated(type="task_updated", task=task))

    async def emit_new_commits(self) -> None:
        """Records a `commit_created` event for every commit since the last one recorded.

        The scheduler commits each finished task itself, so new commits are read from git.
        """
        async with self.commit_lock:
            commits = await asyncio.to_thread(commits_since, self.sandbox, self.last_commit)
            for commit, message in commits:
                await self.emit(
                    None, CommitCreated(type="commit_created", commit=commit, message=message)
                )
                self.last_commit = commit


def commits_since(sandbox: Sandbox, base: str) -> list[tuple[str, str]]:
    """Commits after `base` up to HEAD, oldest first, as (hash, message) pairs."""
    script = f"git log --reverse --format='%H%x1f%B%x1e' {shlex.quote(base)}..HEAD"
    result = sandbox.exec(script, GIT_TIMEOUT_S, 2 * COMMIT_LOG_LIMIT_BYTES)
    if result.exit_code != 0:
        raise RuntimeError(
            f"Could not list the workspace's commits (exit code {result.exit_code}): "
            f"{result.stderr.strip()[:500]}"
        )
    if result.truncated:
        raise RuntimeError(f"The workspace's new commits exceed {COMMIT_LOG_LIMIT_BYTES} bytes")
    commits = []
    for record in result.stdout.split("\x1e"):
        record = record.strip()
        if record:
            commit, _, message = record.partition("\x1f")
            commits.append((commit.strip(), message.strip()))
    return commits
