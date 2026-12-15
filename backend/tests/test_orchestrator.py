import asyncio
import contextlib
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

import docker
import pytest
from pydantic import BaseModel
from sqlmodel import Session, col, select

from app.agents.roles import ENGINEER, SINGLE_AGENT, Role
from app.llm.errors import AgentError
from app.llm.loop import AskUser, RunTool, build_tools
from app.orchestrator import run as orchestrator_run
from app.orchestrator.run import (
    NO_GATE,
    NO_QUESTIONS,
    RUN_OVER,
    SANDBOX_IMAGE_MISSING,
    SANDBOX_UNAVAILABLE,
    UNEXPECTED_FAILURE,
    InvalidRequestError,
    RunConflictError,
    RunStoppedError,
    Team,
    cancel_run,
    execute_run,
    failure_reason,
    resolve_gate,
    start_run,
    submit_answers,
)
from app.sandbox.container import PREVIEW_PORT, Sandbox, container_name, volume_name
from app.schemas.artifacts import (
    AcceptanceCriterion,
    Design,
    ModuleInterface,
    Review,
    ReviewComment,
    Spec,
    TaskPlan,
    TaskResult,
    TestReport,
)
from app.schemas.events import Event
from app.schemas.run import (
    Answer,
    AnswersRequest,
    ClarifyingQuestion,
    DesignApproval,
    FinalApproval,
    Run,
    RunCreate,
    RunSettings,
    SpecApproval,
)
from app.store import runs
from app.store.db import create_tables, get_engine
from app.store.events import stream_events
from app.store.tables import EventRow
from app.tools import tool_definitions

IDEA = "A small Python library with an add function that adds two integers"

SPEC = Spec(
    summary="A Python library with add(a, b).",
    user_stories=["As a developer, I want add(a, b), so that I can add integers."],
    acceptance_criteria=[AcceptanceCriterion(id="AC1", text="add(2, 3) returns 5")],
    out_of_scope=[],
)

DESIGN = Design(
    stack="Python 3.12, pytest",
    file_tree=["calc.py", "test_calc.py", "README.md"],
    interfaces=[ModuleInterface(module="calc.py", description="Adding", signatures=["add(a, b)"])],
    test_command="python -m pytest -q",
    tasks=[
        TaskPlan(
            id="T1",
            title="Adding",
            description="add(a, b) and its test",
            owned_files=["calc.py", "test_calc.py"],
            depends_on=[],
        ),
        TaskPlan(
            id="T2",
            title="Readme",
            description="README.md",
            owned_files=["README.md"],
            depends_on=["T1"],
        ),
    ],
)

FINAL_STATUSES = ("succeeded", "failed", "cancelled")


def _create(settings: RunSettings) -> Run:
    create_tables()
    return runs.create_run(RunCreate(idea=IDEA, constraints="", settings=settings))


async def _events(run_id: str) -> list[Event]:
    """Every event of a run that has ended (the stream closes after the final one)."""
    return [event async for event in stream_events(run_id, 0)]


def _stored_events(run_id: str) -> list[Event]:
    """The events stored so far, for a run that has not ended."""
    with Session(get_engine()) as session:
        rows = session.exec(
            select(EventRow).where(EventRow.run_id == run_id).order_by(col(EventRow.seq))
        )
        return [Event.model_validate(row, from_attributes=True) for row in rows]


def _types(events: list[Event]) -> list[str]:
    return [event.payload.type for event in events]


def _phases(events: list[Event]) -> list[str]:
    return [
        event.payload.model_dump()["phase"]
        for event in events
        if event.payload.type == "phase_changed"
    ]


async def _wait_for(run_id: str, check: Callable[[Run], bool], timeout_s: float) -> Run:
    """Polls the run until `check` holds; fails at once if the run ended otherwise."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        run = await asyncio.to_thread(runs.get_run, run_id)
        assert run is not None
        if check(run):
            return run
        if run.status in FINAL_STATUSES:
            raise AssertionError(f"run ended as {run.status}: {run.failure_reason}")
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"run still {run.status} in phase {run.phase}")
        await asyncio.sleep(0.05)


async def _require(run_id: str) -> Run:
    run = await asyncio.to_thread(runs.get_run, run_id)
    assert run is not None
    return run


def _at_gate(gate: str) -> Callable[[Run], bool]:
    return lambda run: run.open_gate == gate


# --- the Engineer role and failure reasons ---------------------------------------------------


def test_engineer_role_uses_existing_workspace_tools() -> None:
    tools = build_tools(ENGINEER, tool_definitions(ENGINEER.tools))
    assert [tool["name"] for tool in tools] == [*ENGINEER.tools, "submit_task_result"]


def test_failure_reasons_are_readable() -> None:
    assert failure_reason(AgentError("The engineer gave up.")) == "The engineer gave up."
    assert failure_reason(RunStoppedError("Out of rounds.")) == "Out of rounds."
    assert failure_reason(docker.errors.ImageNotFound("no image")) == SANDBOX_IMAGE_MISSING
    assert failure_reason(docker.errors.DockerException("socket")) == SANDBOX_UNAVAILABLE
    assert failure_reason(KeyError("x")) == UNEXPECTED_FAILURE


def test_failure_sets_run_failed_with_readable_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    def from_env() -> docker.DockerClient:
        raise docker.errors.DockerException("Error while fetching server API version")

    monkeypatch.setattr(docker, "from_env", from_env)
    run = _create(RunSettings())

    asyncio.run(execute_run(run.id))

    stored = runs.get_run(run.id)
    assert stored is not None
    assert (stored.status, stored.failure_reason) == ("failed", SANDBOX_UNAVAILABLE)
    assert stored.finished_at is not None
    assert _types(asyncio.run(_events(run.id))) == ["run_failed"]
    assert not orchestrator_run._runs


# --- answers, gates and cancel without a sandbox --------------------------------------------


def _waiting_control(run_id: str) -> orchestrator_run._Control:
    control = orchestrator_run._Control()
    orchestrator_run._runs[run_id] = control
    return control


@pytest.fixture
def run() -> Iterator[Run]:
    run = _create(RunSettings())
    yield run
    orchestrator_run._runs.pop(run.id, None)


def test_requests_for_unknown_runs_raise_not_found() -> None:
    create_tables()
    with pytest.raises(runs.RunNotFoundError):
        asyncio.run(resolve_gate("missing", FinalApproval(gate="final")))
    with pytest.raises(runs.RunNotFoundError):
        asyncio.run(cancel_run("missing"))


def test_requests_conflict_when_the_run_waits_for_nothing(run: Run) -> None:
    with pytest.raises(RunConflictError, match=NO_GATE):
        asyncio.run(resolve_gate(run.id, FinalApproval(gate="final")))
    answers = AnswersRequest(answers=[Answer(question_id="Q1", text="Yes")])
    with pytest.raises(RunConflictError, match=NO_QUESTIONS):
        asyncio.run(submit_answers(run.id, answers))
    with pytest.raises(RunConflictError, match=RUN_OVER):
        asyncio.run(cancel_run(run.id))


def test_resolve_gate_saves_the_edit_and_resumes(run: Run) -> None:
    control = _waiting_control(run.id)
    edited = SPEC.model_copy(update={"summary": "Edited by the user."})

    async def scenario() -> tuple[Run, object]:
        control.gate = "spec"
        control.approval = asyncio.get_running_loop().create_future()
        resolved = await resolve_gate(run.id, SpecApproval(gate="spec", edited_spec=edited))
        return resolved, control.approval.result()

    resolved, approval = asyncio.run(scenario())

    assert resolved.status == "running"
    assert resolved.open_gate is None
    assert isinstance(approval, SpecApproval)
    assert approval.edited_spec == edited
    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.spec == edited
    (event,) = _stored_events(run.id)
    assert event.payload.model_dump() == {"type": "gate_resolved", "gate": "spec", "edited": True}


def test_resolve_gate_rejects_another_gate_and_bad_edits(run: Run) -> None:
    control = _waiting_control(run.id)
    no_criteria = SPEC.model_copy(update={"acceptance_criteria": []})
    cyclic = DESIGN.model_copy(
        update={
            "tasks": [
                TaskPlan(
                    id="T1", title="a", description="", owned_files=["calc.py"], depends_on=["T2"]
                ),
                TaskPlan(
                    id="T2", title="b", description="", owned_files=["README.md"], depends_on=["T1"]
                ),
            ]
        }
    )

    async def scenario() -> None:
        control.gate = "design"
        control.approval = asyncio.get_running_loop().create_future()
        with pytest.raises(RunConflictError, match="of the design, not of the specification"):
            await resolve_gate(run.id, SpecApproval(gate="spec", edited_spec=no_criteria))
        with pytest.raises(InvalidRequestError, match="cycle"):
            await resolve_gate(run.id, DesignApproval(gate="design", edited_design=cyclic))
        assert not control.approval.done()
        assert control.gate == "design"

    asyncio.run(scenario())


def test_submit_answers_checks_the_question_ids(run: Run) -> None:
    control = _waiting_control(run.id)

    async def scenario() -> list[Answer]:
        control.questions = [ClarifyingQuestion(id="Q1", text="Which?")]
        control.answers = asyncio.get_running_loop().create_future()
        with pytest.raises(InvalidRequestError, match="not asked"):
            await submit_answers(
                run.id, AnswersRequest(answers=[Answer(question_id="Q9", text="x")])
            )
        twice = [Answer(question_id="Q1", text="a"), Answer(question_id="Q1", text="b")]
        with pytest.raises(InvalidRequestError, match="only once"):
            await submit_answers(run.id, AnswersRequest(answers=twice))
        answered = await submit_answers(
            run.id, AnswersRequest(answers=[Answer(question_id="Q1", text="This one")])
        )
        assert answered.status == "running"
        with pytest.raises(RunConflictError, match=NO_QUESTIONS):
            await submit_answers(
                run.id, AnswersRequest(answers=[Answer(question_id="Q1", text="x")])
            )
        return control.answers.result()

    assert asyncio.run(scenario()) == [Answer(question_id="Q1", text="This one")]
    assert _types(_stored_events(run.id)) == ["questions_answered"]


def test_cancel_before_the_run_starts_records_it_cancelled(run: Run) -> None:
    async def scenario() -> Run:
        async def never_started() -> None:
            await asyncio.Event().wait()

        control = _waiting_control(run.id)
        control.task = asyncio.get_running_loop().create_task(never_started())
        return await cancel_run(run.id)

    cancelled = asyncio.run(scenario())
    assert cancelled.status == "cancelled"
    assert cancelled.finished_at is not None
    (event,) = asyncio.run(_events(run.id))
    assert event.payload.model_dump() == {"type": "run_finished", "status": "cancelled"}


# --- the whole state machine in the sandbox, with scripted agents ---------------------------


BUGGY_CALC = "def add(a, b):\n    return a - b\n"
CALC = "def add(a, b):\n    return a + b\n"
TEST_CALC = "from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"


class ScriptedTeam:
    """Stands in for `run_agent`: each role does a fixed piece of work through the real tools.

    The first build has a bug that QA wrongly reports as green; the run's own test run
    catches it. The first review asks for a README change. `messages` keeps every first
    message per role.
    """

    def __init__(self, *, ask: bool, fix_bug: bool = True) -> None:
        self.ask = ask
        self.fix_bug = fix_bug
        self.reviews = 0
        self.messages: dict[str, list[str]] = {}

    async def __call__(
        self,
        role: Role,
        instance: int,
        user_message: str,
        *,
        run_tool: RunTool,
        ask_user: AskUser | None = None,
        **_: Any,
    ) -> BaseModel:
        self.messages.setdefault(role.name, []).append(user_message)
        match role.name:
            case "pm":
                if self.ask:
                    assert ask_user is not None
                    answers = await ask_user([ClarifyingQuestion(id="Q1", text="Integers only?")])
                    assert answers == [Answer(question_id="Q1", text="Yes")]
                return SPEC
            case "architect":
                return DESIGN
            case "engineer":
                return await self._engineer(user_message, run_tool)
            case "qa":
                return TestReport(
                    command=DESIGN.test_command, exit_code=0, passed=1, failed=0, failures=[]
                )
            case "reviewer":
                self.reviews += 1
                if self.reviews == 1:
                    comment = ReviewComment(
                        file="README.md",
                        line=None,
                        text="Show how to run the tests.",
                        severity="major",
                    )
                    return Review(verdict="request_changes", comments=[comment])
                return Review(verdict="approve", comments=[])
        raise AssertionError(f"unexpected role {role.name}")

    async def _engineer(self, message: str, run_tool: RunTool) -> TaskResult:
        task_id = message.split("Your task ID is ", 1)[1].split(".", 1)[0]
        writes: dict[str, str] = {}
        if task_id == "T1":
            writes = {"calc.py": BUGGY_CALC, "test_calc.py": TEST_CALC}
        elif task_id == "T2":
            writes = {"README.md": "# calc\n"}
        elif "Fix failing tests" in message:
            writes = {"calc.py": CALC if self.fix_bug else BUGGY_CALC + "\n"}
        elif "Address review comments" in message:
            writes = {"README.md": "# calc\n\nRun the tests with `python -m pytest -q`.\n"}
        for path, content in writes.items():
            output = await run_tool("write_file", {"path": path, "content": content})
            assert not output.is_error, output.text
        return TaskResult(
            task_id=task_id,
            summary=f"Wrote {', '.join(writes)}.",
            files_changed=list(writes),
            notes="",
        )


@pytest.fixture
def docker_client() -> Iterator[docker.DockerClient]:
    client = docker.from_env()
    yield client
    client.close()


@pytest.fixture
def cleanup(docker_client: docker.DockerClient) -> Iterator[list[str]]:
    """Run IDs whose container and volume are deleted after the test."""
    run_ids: list[str] = []
    yield run_ids
    for run_id in run_ids:
        with contextlib.suppress(docker.errors.NotFound):
            docker_client.containers.get(container_name(run_id)).remove(force=True)
        with contextlib.suppress(docker.errors.NotFound):
            docker_client.volumes.get(volume_name(run_id)).remove(force=True)


def _preview_listening(run_id: str) -> bool:
    client = docker.from_env()
    try:
        check = (
            "python -c 'import socket; "
            f'socket.create_connection(("127.0.0.1", {PREVIEW_PORT}), timeout=2)\''
        )
        return Sandbox.attach(client, run_id).exec(check, 30, 4096).exit_code == 0
    finally:
        client.close()


def _assert_container_removed_volume_kept(client: docker.DockerClient, run_id: str) -> None:
    with pytest.raises(docker.errors.NotFound):
        client.containers.get(container_name(run_id))
    client.volumes.get(volume_name(run_id))


@pytest.mark.docker
def test_scripted_run_goes_through_every_phase_gate_and_feedback_loop(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    team = ScriptedTeam(ask=True)
    monkeypatch.setattr(orchestrator_run, "run_agent", team)
    run = _create(RunSettings(auto_approve=False, max_parallel_engineers=2, max_iterations=3))
    cleanup.append(run.id)
    edited_spec = SPEC.model_copy(update={"summary": "Adds two integers. Edited."})

    async def scenario() -> Run:
        start_run(run.id)
        task = orchestrator_run._runs[run.id].task
        assert task is not None
        waiting = await _wait_for(run.id, lambda r: r.status == "waiting_for_user", 60)
        assert waiting.open_gate is None  # questions, not a gate
        answers = AnswersRequest(answers=[Answer(question_id="Q1", text="Yes")])
        assert (await submit_answers(run.id, answers)).status == "running"

        await _wait_for(run.id, _at_gate("spec"), 60)
        await resolve_gate(run.id, SpecApproval(gate="spec", edited_spec=edited_spec))
        await _wait_for(run.id, _at_gate("design"), 60)
        await resolve_gate(run.id, DesignApproval(gate="design", edited_design=None))
        final = await _wait_for(run.id, _at_gate("final"), 240)
        assert final.phase == "done"
        # The container stays until the user accepts, so a preview stays possible.
        docker_client.containers.get(container_name(run.id))
        assert not _preview_listening(run.id)  # the project has no index.html
        await resolve_gate(run.id, FinalApproval(gate="final"))
        await task
        _assert_container_removed_volume_kept(docker_client, run.id)
        return await _require(run.id)

    finished = asyncio.run(scenario())

    assert finished.failure_reason is None
    assert finished.status == "succeeded"
    assert finished.open_gate is None
    assert finished.finished_at is not None
    events = asyncio.run(_events(run.id))
    types = _types(events)
    assert _phases(events) == [
        "spec", "design",
        "build", "test",  # QA said green, but the run's own test run failed
        "build", "test", "review",  # the review asked for changes
        "build", "test", "review",
        "done",
    ]  # fmt: skip
    assert types.count("questions_asked") == types.count("questions_answered") == 1
    assert types.count("gate_opened") == types.count("gate_resolved") == 3
    assert types[-1] == "run_finished"
    commits = [
        event.payload.model_dump()["message"]
        for event in events
        if event.payload.type == "commit_created"
    ]
    assert [message.split("\n")[0] for message in commits] == [
        "T1: Adding",
        "T2: Readme",
        'F1-1: Fix failing tests in "Adding"',
        'F2-1: Address review comments on "Readme"',
    ]

    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.spec == edited_spec
    assert detail.design == DESIGN
    assert [
        (task.id, task.status, task.kind, task.source, task.iteration) for task in detail.tasks
    ] == [
        ("T1", "done", "build", "design", 0),
        ("T2", "done", "build", "design", 0),
        ("F1-1", "done", "fix", "test_failure", 1),
        ("F2-1", "done", "fix", "review", 2),
    ]
    assert detail.test_report is not None and detail.test_report.failed == 0
    assert detail.review is not None and detail.review.verdict == "approve"
    # The Architect built on the user's edited spec.
    assert "Edited." in team.messages["architect"][0]


@pytest.mark.docker
def test_iteration_cap_fails_the_run_naming_what_still_fails(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator_run, "run_agent", ScriptedTeam(ask=False, fix_bug=False))
    run = _create(RunSettings(auto_approve=True, max_iterations=2))
    cleanup.append(run.id)

    asyncio.run(execute_run(run.id))

    stored = runs.get_run(run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason is not None
    assert "2 rounds" in stored.failure_reason
    assert "test_add" in stored.failure_reason
    events = asyncio.run(_events(run.id))
    assert _phases(events) == ["spec", "design", "build", "test", "build", "test"]
    assert "gate_opened" not in _types(events)
    _assert_container_removed_volume_kept(docker_client, run.id)


@pytest.mark.docker
def test_cancel_at_a_gate_removes_the_container_and_ends_the_run(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator_run, "run_agent", ScriptedTeam(ask=False))
    run = _create(RunSettings(auto_approve=False))
    cleanup.append(run.id)

    async def scenario() -> Run:
        start_run(run.id)
        await _wait_for(run.id, _at_gate("spec"), 60)
        cancelled = await cancel_run(run.id)
        with pytest.raises(RunConflictError, match=RUN_OVER):
            await cancel_run(run.id)
        return cancelled

    cancelled = asyncio.run(scenario())

    assert cancelled.status == "cancelled"
    assert cancelled.open_gate is None
    assert cancelled.finished_at is not None
    events = asyncio.run(_events(run.id))
    assert events[-1].payload.model_dump() == {"type": "run_finished", "status": "cancelled"}
    _assert_container_removed_volume_kept(docker_client, run.id)


@pytest.mark.docker
def test_budget_stops_the_run_before_the_next_agent(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    team = ScriptedTeam(ask=False)

    async def spending_team(
        role: Role, instance: int, user_message: str, **kwargs: Any
    ) -> BaseModel:
        kwargs["cost"].add(0.75)  # each agent step costs as much as a real one might
        return await team(role, instance, user_message, **kwargs)

    monkeypatch.setattr(orchestrator_run, "run_agent", spending_team)
    run = _create(RunSettings(auto_approve=True, budget_usd=1.0))
    cleanup.append(run.id)

    asyncio.run(execute_run(run.id))

    stored = runs.get_run(run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason is not None
    assert "$1.00 budget" in stored.failure_reason
    # The PM and the Architect ran; no Engineer started after the budget was used up.
    assert set(team.messages) == {"pm", "architect"}
    _assert_container_removed_volume_kept(docker_client, run.id)


# --- the ablation teams, with scripted agents ------------------------------------------------


async def _run_to_final_gate(run_id: str, team: Team) -> Run:
    """Runs `team` until the final gate, accepts the result and returns the ended run."""
    task = asyncio.get_running_loop().create_task(execute_run(run_id, team))
    await _wait_for(run_id, _at_gate("final"), 240)
    await resolve_gate(run_id, FinalApproval(gate="final"))
    await task
    return await _require(run_id)


def _commit_subjects(events: list[Event]) -> list[str]:
    return [
        event.payload.model_dump()["message"].split("\n")[0]
        for event in events
        if event.payload.type == "commit_created"
    ]


@pytest.mark.docker
def test_team_without_reviewer_ends_when_the_tests_pass(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    team = ScriptedTeam(ask=False)
    monkeypatch.setattr(orchestrator_run, "run_agent", team)
    run = _create(RunSettings(auto_approve=True, max_iterations=3))
    cleanup.append(run.id)

    finished = asyncio.run(_run_to_final_gate(run.id, "no_reviewer"))

    assert finished.failure_reason is None
    assert finished.status == "succeeded"
    events = asyncio.run(_events(run.id))
    assert _phases(events) == [
        "spec", "design",
        "build", "test",  # the run's own test run caught the bug QA missed
        "build", "test",
        "done",
    ]  # fmt: skip
    assert "reviewer" not in team.messages
    assert _commit_subjects(events) == [
        "T1: Adding",
        "T2: Readme",
        'F1-1: Fix failing tests in "Adding"',
    ]
    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.test_report is not None and detail.test_report.failed == 0
    assert detail.review is None


class ScriptedSingleAgent:
    """Stands in for `run_agent` in the single-agent team: it builds `calc.py` with a bug and
    reports its tests green; the run's own test run catches the bug, and the fix round fixes
    it unless `fix_bug` is False. `messages` keeps every first message."""

    def __init__(self, *, fix_bug: bool = True, extra_files: dict[str, str] | None = None) -> None:
        self.fix_bug = fix_bug
        self.extra_files = extra_files or {}
        self.roles: list[Role] = []
        self.messages: list[str] = []

    async def __call__(
        self, role: Role, instance: int, user_message: str, *, run_tool: RunTool, **_: Any
    ) -> BaseModel:
        self.roles.append(role)
        self.messages.append(user_message)
        if "tests failed. Fix it." in user_message:
            writes = {"calc.py": CALC if self.fix_bug else BUGGY_CALC + "\n"}
        else:
            writes = {
                "calc.py": BUGGY_CALC,
                "test_calc.py": TEST_CALC,
                "README.md": "# calc\n",
                **self.extra_files,
            }
        for path, content in writes.items():
            output = await run_tool("write_file", {"path": path, "content": content})
            assert not output.is_error, output.text
        return TestReport(command=DESIGN.test_command, exit_code=0, passed=1, failed=0, failures=[])


@pytest.mark.docker
def test_single_agent_builds_tests_and_fixes_alone(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = ScriptedSingleAgent()
    monkeypatch.setattr(orchestrator_run, "run_agent", agent)
    create_tables()
    run = runs.create_run(
        RunCreate(
            idea=IDEA,
            constraints="A module calc.py at the workspace root.",
            settings=RunSettings(auto_approve=True, max_iterations=3),
        )
    )
    cleanup.append(run.id)

    finished = asyncio.run(_run_to_final_gate(run.id, "single_agent"))

    assert finished.failure_reason is None
    assert finished.status == "succeeded"
    assert agent.roles == [SINGLE_AGENT, SINGLE_AGENT]
    first, fix = agent.messages
    assert IDEA in first and "A module calc.py at the workspace root." in first
    assert "Your task ID is T1." in first
    assert "Your task ID is F1-1." in fix and "test_add" in fix and IDEA in fix

    events = asyncio.run(_events(run.id))
    assert _phases(events) == ["build", "test", "build", "test", "done"]
    assert _commit_subjects(events) == [
        "T1: Build and test the project",
        'F1-1: Fix failing tests in "Build and test the project"',
    ]
    assert _types(events).count("gate_opened") == 1  # only the final gate
    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.spec is None and detail.design is None and detail.review is None
    assert detail.test_report is not None
    assert (detail.test_report.command, detail.test_report.failed) == (DESIGN.test_command, 0)
    assert [
        (task.id, task.status, task.kind, task.source, task.iteration) for task in detail.tasks
    ] == [
        ("T1", "done", "build", "design", 0),
        ("F1-1", "done", "fix", "test_failure", 1),
    ]
    _assert_container_removed_volume_kept(docker_client, run.id)


@pytest.mark.docker
def test_single_agent_stops_at_the_iteration_cap(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator_run, "run_agent", ScriptedSingleAgent(fix_bug=False))
    run = _create(RunSettings(auto_approve=True, max_iterations=2))
    cleanup.append(run.id)

    asyncio.run(execute_run(run.id, "single_agent"))

    stored = runs.get_run(run.id)
    assert stored is not None
    assert stored.status == "failed"
    assert stored.failure_reason is not None
    assert "2 rounds" in stored.failure_reason and "test_add" in stored.failure_reason
    events = asyncio.run(_events(run.id))
    assert _phases(events) == ["build", "test", "build", "test"]
    _assert_container_removed_volume_kept(docker_client, run.id)


# --- the preview of a finished web page ---------------------------------------------------


@pytest.mark.docker
def test_finished_web_page_is_previewed_until_the_user_accepts(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    page = "<!doctype html><title>Calc</title><h1>Calculator</h1>\n"
    monkeypatch.setattr(
        orchestrator_run, "run_agent", ScriptedSingleAgent(extra_files={"index.html": page})
    )
    run = _create(RunSettings(auto_approve=True))
    cleanup.append(run.id)

    async def scenario() -> Run:
        task = asyncio.get_running_loop().create_task(execute_run(run.id, "single_agent"))
        await _wait_for(run.id, _at_gate("final"), 240)
        port = Sandbox.attach(docker_client, run.id).preview_host_port()
        url = f"http://127.0.0.1:{port}/index.html"
        body = await asyncio.to_thread(_fetch, url)
        assert body == page
        await resolve_gate(run.id, FinalApproval(gate="final"))
        await task
        return await _require(run.id)

    finished = asyncio.run(scenario())

    assert finished.status == "succeeded"
    _assert_container_removed_volume_kept(docker_client, run.id)


@pytest.mark.docker
def test_cancel_at_the_final_gate_removes_the_previewed_container(
    docker_client: docker.DockerClient, cleanup: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        orchestrator_run,
        "run_agent",
        ScriptedSingleAgent(extra_files={"index.html": "<h1>Calculator</h1>\n"}),
    )
    run = _create(RunSettings(auto_approve=True))
    cleanup.append(run.id)

    async def scenario() -> Run:
        # Registered as start_run does, so cancel_run can reach the run's task.
        control = orchestrator_run._Control()
        orchestrator_run._runs[run.id] = control
        task = asyncio.get_running_loop().create_task(execute_run(run.id, "single_agent"))
        control.task = task
        await _wait_for(run.id, _at_gate("final"), 240)
        assert _preview_listening(run.id)
        cancelled = await cancel_run(run.id)
        await task
        return cancelled

    cancelled = asyncio.run(scenario())

    assert cancelled.status == "cancelled"
    _assert_container_removed_volume_kept(docker_client, run.id)


def _fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310  (an http URL built by the test)
        body: bytes = response.read()
        return body.decode()


# --- end to end with Claude ------------------------------------------------------------------


@pytest.mark.llm
@pytest.mark.docker
def test_small_idea_runs_through_every_phase_with_auto_approve(
    docker_client: docker.DockerClient, cleanup: list[str]
) -> None:
    run = _create(RunSettings(auto_approve=True, max_parallel_engineers=2, budget_usd=15.0))
    cleanup.append(run.id)

    async def scenario() -> Run:
        start_run(run.id)
        task = orchestrator_run._runs[run.id].task
        assert task is not None
        await _wait_for(run.id, _at_gate("final"), 30 * 60)
        await resolve_gate(run.id, FinalApproval(gate="final"))
        await task
        return await _require(run.id)

    finished = asyncio.run(scenario())

    assert finished.failure_reason is None
    assert finished.status == "succeeded"
    assert finished.cost_usd > 0
    events = asyncio.run(_events(run.id))
    phases = _phases(events)
    assert phases[:4] == ["spec", "design", "build", "test"]
    assert phases[-2:] == ["review", "done"]
    types = _types(events)
    for submitted in (
        "spec_submitted",
        "design_submitted",
        "task_result_submitted",
        "test_report_submitted",
        "review_submitted",
    ):
        assert submitted in types
    assert "commit_created" in types
    assert types.count("gate_opened") == 1  # only the final gate
    detail = runs.get_run_detail(run.id)
    assert detail is not None
    assert detail.test_report is not None and detail.test_report.failed == 0
    assert detail.review is not None and detail.review.verdict == "approve"
    _assert_container_removed_volume_kept(docker_client, run.id)
