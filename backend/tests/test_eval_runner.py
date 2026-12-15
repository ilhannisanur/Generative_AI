"""Tests for eval/run_eval.py and eval/charts.py that need neither Claude nor Docker."""

import asyncio
import importlib
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, get_args

import pytest

from app.orchestrator.run import Team
from app.sandbox.testrun import TestRun
from app.schemas.artifacts import Task, TestReport
from app.schemas.events import AgentRef, Event
from app.schemas.run import AnswersRequest, FinalApproval, RunDetail, RunSettings

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
sys.path.insert(0, str(EVAL_DIR))
run_eval = importlib.import_module("run_eval")
charts = importlib.import_module("charts")

START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def make_row(**changes: Any) -> Any:
    values: dict[str, Any] = {
        "spec": "word_freq",
        "mode": "team",
        "repeat": 1,
        "team": "full",
        "max_parallel_engineers": 2,
        "budget_usd": 5.0,
        "max_iterations": 3,
        "spec_sha256": run_eval.spec_sha256("word_freq"),
        "run_id": "r1",
        "status": "succeeded",
        "failure_reason": "",
        "hidden_passed": 9,
        "hidden_failed": 1,
        "hidden_pass_rate": 0.9,
        "tests_green": True,
        "fix_rounds": 1,
        "input_tokens": 1200,
        "output_tokens": 300,
        "cost_usd": 0.5,
        "wall_clock_s": 120.0,
        "human_interventions": 0,
    }
    values.update(changes)
    return run_eval.EvalRow(**values)


def make_task(task_id: str, iteration: int) -> Task:
    return Task(
        id=task_id,
        title=f"Task {task_id}",
        description="",
        owned_files=[f"{task_id}.py"],
        depends_on=[],
        status="done",
        kind="build" if iteration == 0 else "fix",
        source="design" if iteration == 0 else "test_failure",
        iteration=iteration,
    )


def make_detail(**changes: Any) -> RunDetail:
    values: dict[str, Any] = {
        "id": "run1",
        "idea": "A word frequency tool",
        "constraints": "Python",
        "settings": RunSettings(auto_approve=True),
        "phase": "done",
        "status": "succeeded",
        "open_gate": None,
        "cost_usd": 0.4567891,
        "created_at": START,
        "finished_at": START + timedelta(seconds=95.44),
        "failure_reason": None,
        "spec": None,
        "design": None,
        "tasks": [make_task("T1", 0), make_task("T2", 0), make_task("T3", 2)],
        "test_report": TestReport(command="pytest", exit_code=0, passed=12, failed=0, failures=[]),
        "review": None,
    }
    values.update(changes)
    return RunDetail(**values)


def make_event(seq: int, payload: dict[str, Any]) -> Event:
    return Event.model_validate(
        {
            "run_id": "run1",
            "seq": seq,
            "timestamp": START,
            "agent": AgentRef(role="pm", instance=1),
            "payload": payload,
        }
    )


def usage(
    input_tokens: int, output_tokens: int, cache_read: int, cache_write: int
) -> dict[str, Any]:
    return {
        "type": "usage",
        "model": "claude-opus-5-5",
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": cache_write,
        "cost_usd": 0.1,
        "run_cost_usd": 0.1,
    }


def hidden(passed: int, failed: int) -> TestRun:
    return TestRun(
        command="pytest", exit_code=0, passed=passed, failed=failed, failures=[], output=""
    )


# --- specs and the matrix --------------------------------------------------------------------


def test_parse_spec_splits_idea_and_constraints() -> None:
    text = "# Title\n\n## Idea\n\nBuild a thing.\nTwo lines.\n\n## Constraints\n\n- One\n- Two\n"
    assert run_eval.parse_spec(text) == ("Build a thing.\nTwo lines.", "- One\n- Two")


@pytest.mark.parametrize(
    "text",
    ["## Idea\n\nOnly an idea.\n", "## Idea\n\n## Constraints\n\n- One\n"],
)
def test_parse_spec_needs_both_sections(text: str) -> None:
    with pytest.raises(ValueError, match="Idea"):
        run_eval.parse_spec(text)


def test_every_benchmark_spec_becomes_a_valid_run() -> None:
    for spec in run_eval.spec_names():
        for mode in run_eval.MODES:
            create = run_eval.run_create(spec, mode, budget_usd=4.0, max_iterations=2)
            assert create.settings.auto_approve
            assert create.settings.budget_usd == 4.0
            assert create.settings.max_iterations == 2
            assert create.idea and create.constraints


def test_modes_are_the_ablations_of_the_evaluation() -> None:
    assert {
        name: (mode.team, mode.max_parallel_engineers) for name, mode in run_eval.MODES.items()
    } == {
        "team": ("full", 2),
        "team-1-engineer": ("full", 1),
        "no-reviewer": ("no_reviewer", 2),
        "single-agent": ("single_agent", 1),
    }
    assert {mode.team for mode in run_eval.MODES.values()} == set(get_args(Team))


@pytest.mark.parametrize(
    ("mode", "engineers"),
    [("team", 2), ("team-1-engineer", 1), ("no-reviewer", 2), ("single-agent", 1)],
)
def test_modes_set_the_number_of_parallel_engineers(mode: str, engineers: int) -> None:
    create = run_eval.run_create("word_freq", mode, 5.0, 3)
    assert create.settings.max_parallel_engineers == engineers


@pytest.mark.parametrize("mode", ["team", "no-reviewer", "single-agent"])
def test_drive_run_runs_the_mode_team_and_accepts_the_result(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    calls: list[tuple[str, object]] = []

    async def fake_execute_run(run_id: str, team: str) -> None:
        calls.append(("execute_run", (run_id, team)))

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        calls.append(("stream_events", (run_id, after_seq)))
        yield make_event(1, {"type": "gate_opened", "gate": "final"})
        yield make_event(2, {"type": "run_finished", "status": "succeeded"})

    async def fake_resolve_gate(run_id: str, approval: FinalApproval) -> None:
        calls.append(("resolve_gate", (run_id, approval.gate)))

    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    monkeypatch.setattr(run_eval, "resolve_gate", fake_resolve_gate)
    tally = asyncio.run(run_eval.drive_run("run1", run_eval.MODES[mode].team))
    assert tally.events == 2
    assert ("execute_run", ("run1", run_eval.MODES[mode].team)) in calls
    assert ("stream_events", ("run1", 0)) in calls
    assert ("resolve_gate", ("run1", "final")) in calls


def test_drive_run_answers_the_pm_questions(monkeypatch: pytest.MonkeyPatch) -> None:
    answered: list[AnswersRequest] = []

    async def fake_execute_run(run_id: str, team: str) -> None:
        return None

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        questions = [{"id": "q1", "text": "Which?"}, {"id": "q2", "text": "How?"}]
        yield make_event(1, {"type": "questions_asked", "questions": questions})
        yield make_event(2, {"type": "run_failed", "reason": "Stopped."})

    async def fake_submit_answers(run_id: str, body: AnswersRequest) -> None:
        answered.append(body)

    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    monkeypatch.setattr(run_eval, "submit_answers", fake_submit_answers)
    asyncio.run(run_eval.drive_run("run1", "full"))
    assert [(answer.question_id, answer.text) for body in answered for answer in body.answers] == [
        ("q1", run_eval.QUESTION_ANSWER),
        ("q2", run_eval.QUESTION_ANSWER),
    ]


def test_drive_run_refuses_a_gate_other_than_the_final_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_run(run_id: str, team: str) -> None:
        await asyncio.sleep(60)

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        yield make_event(1, {"type": "gate_opened", "gate": "spec"})

    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    with pytest.raises(RuntimeError, match="spec gate"):
        asyncio.run(run_eval.drive_run("run1", "full"))


def test_drive_run_raises_when_the_run_cannot_record_its_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake_execute_run(run_id: str, team: str) -> None:
        raise OSError("database is gone")

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        await asyncio.sleep(60)
        yield make_event(1, {"type": "phase_changed", "phase": "spec"})

    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    with pytest.raises(OSError, match="database is gone"):
        asyncio.run(run_eval.drive_run("run1", "full"))


def test_plan_jobs_covers_specs_modes_and_repeats_in_order() -> None:
    jobs = run_eval.plan_jobs(["a", "b"], ["team", "team-1-engineer"], 2)
    assert [job.key for job in jobs] == [
        ("a", "team", 1),
        ("a", "team", 2),
        ("a", "team-1-engineer", 1),
        ("a", "team-1-engineer", 2),
        ("b", "team", 1),
        ("b", "team", 2),
        ("b", "team-1-engineer", 1),
        ("b", "team-1-engineer", 2),
    ]


def test_pending_jobs_skips_rows_already_done() -> None:
    jobs = run_eval.plan_jobs(["word_freq"], ["team"], 3)
    done = [make_row(repeat=2), make_row(spec="other", repeat=1)]
    assert [job.repeat for job in run_eval.pending_jobs(jobs, done)] == [1, 3]


def test_csv_round_trip_and_resume(tmp_path: Path) -> None:
    path = tmp_path / "report" / "eval.csv"
    assert run_eval.read_rows(path) == []
    first = make_row(failure_reason='Stopped: "budget", reached', tests_green=False)
    second = make_row(repeat=2, mode="team-1-engineer", hidden_pass_rate=0.3333)
    run_eval.append_row(path, first)
    run_eval.append_row(path, second)
    assert run_eval.read_rows(path) == [first, second]
    assert path.read_text(encoding="utf-8").splitlines()[0] == ",".join(run_eval.CSV_FIELDS)


def test_csv_with_other_columns_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "eval.csv"
    path.write_text("spec,mode\nword_freq,team\n", encoding="utf-8")
    with pytest.raises(ValueError, match="columns"):
        run_eval.read_rows(path)


def test_cost_estimate_uses_finished_runs_when_there_are_some() -> None:
    assert run_eval.cost_per_run([], 1.5) == (1.5, "--cost-per-run")
    rows = [make_row(cost_usd=0.5), make_row(cost_usd=1.0)]
    assert run_eval.cost_per_run(rows, 1.5) == (0.75, "the mean of 2 finished runs")


def test_plan_jobs_refuses_a_spec_or_mode_named_twice() -> None:
    with pytest.raises(ValueError, match="mode can be named only once: single-agent"):
        run_eval.plan_jobs(["word_freq"], ["single-agent", "team", "single-agent"], 1)
    with pytest.raises(ValueError, match="spec can be named only once: lru_cache"):
        run_eval.plan_jobs(["lru_cache", "lru_cache"], ["team"], 1)


def test_append_row_starts_a_new_line_after_a_last_line_without_one(tmp_path: Path) -> None:
    path = tmp_path / "eval.csv"
    first = make_row()
    run_eval.append_row(path, first)
    path.write_bytes(path.read_bytes().rstrip(b"\r\n"))
    second = make_row(repeat=2)
    run_eval.append_row(path, second)
    assert run_eval.read_rows(path) == [first, second]


def test_append_row_writes_the_header_into_an_empty_file(tmp_path: Path) -> None:
    path = tmp_path / "eval.csv"
    path.write_bytes(b"")
    row = make_row()
    run_eval.append_row(path, row)
    assert run_eval.read_rows(path) == [row]


def test_rows_of_the_same_conditions_have_no_problems() -> None:
    rows = [
        make_row(),
        make_row(mode="single-agent", team="single_agent", max_parallel_engineers=1),
    ]
    assert run_eval.condition_problems(rows, 5.0, 3) == []


@pytest.mark.parametrize(
    ("changes", "budget", "iterations", "problem"),
    [
        ({}, 2.0, 3, "ran with --budget-usd 5.0"),
        ({}, 5.0, 2, "ran with --max-iterations 3"),
        ({"spec_sha256": "0" * 64}, 5.0, 3, "earlier version of the spec"),
        ({"mode": "solo"}, 5.0, 3, "mode that no longer exists"),
        ({"max_parallel_engineers": 1}, 5.0, 3, "mode with other settings"),
        ({"team": "no_reviewer"}, 5.0, 3, "mode with other settings"),
        ({"spec": "chess_engine"}, 5.0, 3, "spec that no longer exists"),
    ],
)
def test_rows_of_other_conditions_are_problems(
    changes: dict[str, Any], budget: float, iterations: int, problem: str
) -> None:
    (found,) = run_eval.condition_problems([make_row(**changes)], budget, iterations)
    assert problem in found


def test_spec_hash_covers_the_spec_and_its_hidden_tests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    specs, hidden_tests = tmp_path / "specs", tmp_path / "hidden_tests"
    (hidden_tests / "demo" / "__pycache__").mkdir(parents=True)
    specs.mkdir()
    (specs / "demo.md").write_text("## Idea\n\nA.\n\n## Constraints\n\n- B\n", encoding="utf-8")
    (hidden_tests / "demo" / "test_demo.py").write_text("def test_a(): pass\n", encoding="utf-8")
    monkeypatch.setattr(run_eval, "SPECS_DIR", specs)
    monkeypatch.setattr(run_eval, "HIDDEN_TESTS_DIR", hidden_tests)
    first = run_eval.spec_sha256("demo")
    (hidden_tests / "demo" / "__pycache__" / "x.pyc").write_bytes(b"cache")
    assert run_eval.spec_sha256("demo") == first
    (hidden_tests / "demo" / "test_demo.py").write_text("def test_b(): pass\n", encoding="utf-8")
    second = run_eval.spec_sha256("demo")
    assert second != first
    (specs / "demo.md").write_text("## Idea\n\nC.\n\n## Constraints\n\n- B\n", encoding="utf-8")
    assert run_eval.spec_sha256("demo") not in (first, second)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--cost-per-run", "-1"], "--cost-per-run must be a finite number"),
        (["--cost-per-run", "nan"], "--cost-per-run must be a finite number"),
        (["--cost-per-run", "inf"], "--cost-per-run must be a finite number"),
        (["--budget-usd", "nan"], "budget_usd"),
        (["--budget-usd", "0"], "budget_usd"),
        (["--max-iterations", "0"], "max_iterations"),
        (["--repeats", "0"], "--repeats must be at least 1"),
        (["--modes", "team", "team"], "mode can be named only once: team"),
    ],
)
def test_main_refuses_bad_options_before_asking(
    argv: list[str], message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exit_info:
        run_eval.main([*argv, "--csv", str(tmp_path / "eval.csv")])
    assert exit_info.value.code == 2
    assert message in capsys.readouterr().err


def test_main_refuses_an_empty_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(run_eval, "plan_jobs", lambda specs, modes, repeats: [])
    with pytest.raises(SystemExit) as exit_info:
        run_eval.main(["--csv", str(tmp_path / "eval.csv")])
    assert exit_info.value.code == 2
    assert "nothing to run" in capsys.readouterr().err


def test_main_refuses_a_csv_of_other_conditions_without_asking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "eval.csv"
    run_eval.append_row(path, make_row(budget_usd=2.0))

    def no_input(prompt: str) -> str:
        raise AssertionError("asked to start")

    monkeypatch.setattr("builtins.input", no_input)
    assert run_eval.main(["--csv", str(path), "--specs", "word_freq"]) == 2
    assert "made under other conditions" in capsys.readouterr().err


def test_spec_hash_is_computed_once_per_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def counting_hash(spec: str) -> str:
        calls.append(spec)
        return "h"

    monkeypatch.setattr(run_eval, "spec_sha256", counting_hash)
    rows = [
        make_row(spec_sha256="h", repeat=1),
        make_row(spec_sha256="h", repeat=2),
        make_row(
            spec_sha256="h", mode="single-agent", team="single_agent", max_parallel_engineers=1
        ),
        make_row(spec="lru_cache", spec_sha256="h"),
    ]
    calls.clear()  # make_row's default hash went through the fake too
    assert run_eval.condition_problems(rows, 5.0, 3) == []
    assert calls == ["word_freq", "lru_cache"]


def test_run_job_writes_no_row_when_the_spec_changes_during_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hashes = iter(["before", "after"])

    class FakeRuns:
        @staticmethod
        def create_run(body: Any) -> Any:
            return make_detail(id="run9", settings=body.settings)

        @staticmethod
        def get_run_detail(run_id: str) -> RunDetail:
            return make_detail(id=run_id)

    async def fake_execute_run(run_id: str, team: str) -> None:
        return None

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        yield make_event(1, {"type": "run_finished", "status": "succeeded"})

    monkeypatch.setattr(run_eval, "spec_sha256", lambda spec: next(hashes))
    monkeypatch.setattr(run_eval, "runs", FakeRuns)
    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    monkeypatch.setattr(run_eval, "score", lambda client, settings, spec, *, run_id: hidden(5, 0))
    job = run_eval.Job("word_freq", "team", 1)
    with pytest.raises(RuntimeError, match="changed during run run9"):
        asyncio.run(run_eval.run_job(job, None, budget_usd=5.0, max_iterations=3))


def test_append_row_reads_only_the_last_byte(tmp_path: Path) -> None:
    path = tmp_path / "eval.csv"
    run_eval.append_row(path, make_row())
    assert run_eval._last_byte(path) == b"\n"
    path.write_bytes(b"x")
    assert run_eval._last_byte(path) == b"x"


@pytest.mark.parametrize("mode", list(run_eval.MODES))
def test_run_job_runs_each_mode_with_its_team_and_settings(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[Any] = []
    executed: list[tuple[str, str]] = []
    expected = run_eval.MODES[mode]

    class FakeRuns:
        @staticmethod
        def create_run(body: Any) -> Any:
            created.append(body)
            return make_detail(id="run9", settings=body.settings)

        @staticmethod
        def get_run_detail(run_id: str) -> RunDetail:
            return make_detail(id=run_id, settings=created[0].settings)

    async def fake_execute_run(run_id: str, team: str) -> None:
        executed.append((run_id, team))

    async def fake_stream_events(run_id: str, after_seq: int) -> AsyncIterator[Event]:
        yield make_event(1, usage(10, 2, 0, 0))
        yield make_event(2, {"type": "run_finished", "status": "succeeded"})

    def fake_score(client: Any, settings: Any, spec: str, *, run_id: str) -> TestRun:
        assert (spec, run_id) == ("word_freq", "run9")
        return hidden(5, 0)

    monkeypatch.setattr(run_eval, "runs", FakeRuns)
    monkeypatch.setattr(run_eval, "execute_run", fake_execute_run)
    monkeypatch.setattr(run_eval, "stream_events", fake_stream_events)
    monkeypatch.setattr(run_eval, "score", fake_score)
    job = run_eval.Job("word_freq", mode, 1)
    row = asyncio.run(run_eval.run_job(job, None, budget_usd=4.0, max_iterations=2))
    assert executed == [("run9", expected.team)]
    settings = created[0].settings
    assert settings.auto_approve
    assert settings.max_parallel_engineers == expected.max_parallel_engineers
    assert (settings.budget_usd, settings.max_iterations) == (4.0, 2)
    assert (row.mode, row.team, row.max_parallel_engineers) == (
        mode,
        expected.team,
        expected.max_parallel_engineers,
    )
    assert (row.budget_usd, row.max_iterations) == (4.0, 2)
    assert row.spec_sha256 == run_eval.spec_sha256("word_freq")
    assert (row.input_tokens, row.output_tokens, row.hidden_pass_rate) == (10, 2, 1.0)


# --- metrics ---------------------------------------------------------------------------------


def test_eval_row_collects_every_metric() -> None:
    events = [
        make_event(1, {"type": "phase_changed", "phase": "spec"}),
        make_event(2, usage(100, 20, 1000, 50)),
        make_event(
            3,
            {
                "type": "questions_asked",
                "questions": [{"id": "q1", "text": "Which?"}, {"id": "q2", "text": "How?"}],
            },
        ),
        make_event(4, {"type": "questions_answered"}),
        make_event(5, usage(10, 5, 0, 0)),
        make_event(6, {"type": "gate_opened", "gate": "final"}),
        make_event(7, {"type": "gate_resolved", "gate": "final", "edited": False}),
        make_event(8, {"type": "run_finished", "status": "succeeded"}),
    ]
    tally = run_eval.RunTally()
    for event in events:
        tally.add(event)
    job = run_eval.Job("word_freq", "team", 2)
    row = run_eval.eval_row(job, make_detail(), tally, hidden(7, 3), "abc123")
    assert row == make_row(
        repeat=2,
        spec_sha256="abc123",
        run_id="run1",
        hidden_passed=7,
        hidden_failed=3,
        hidden_pass_rate=0.7,
        tests_green=True,
        fix_rounds=2,
        input_tokens=1160,
        output_tokens=25,
        cost_usd=0.456789,
        wall_clock_s=95.4,
        human_interventions=2,
    )


def test_eval_row_of_a_failed_run() -> None:
    detail = make_detail(
        status="failed",
        failure_reason="The spending limit was reached.",
        tasks=[make_task("T1", 0)],
        test_report=TestReport(command="pytest", exit_code=1, passed=2, failed=1, failures=[]),
    )
    job = run_eval.Job("word_freq", "team", 1)
    row = run_eval.eval_row(job, detail, run_eval.RunTally(), hidden(0, 4), "abc")
    assert row.status == "failed"
    assert row.failure_reason == "The spending limit was reached."
    assert row.hidden_pass_rate == 0.0
    assert not row.tests_green
    assert row.fix_rounds == 0
    assert row.input_tokens == row.output_tokens == row.human_interventions == 0


def test_eval_row_without_tasks_or_test_report() -> None:
    detail = make_detail(status="failed", tasks=[], test_report=None)
    job = run_eval.Job("word_freq", "team", 1)
    row = run_eval.eval_row(job, detail, run_eval.RunTally(), hidden(0, 1), "abc")
    assert row.fix_rounds == 0
    assert not row.tests_green


def test_eval_row_refuses_an_unfinished_run_or_no_hidden_tests() -> None:
    job = run_eval.Job("word_freq", "team", 1)
    with pytest.raises(ValueError, match="not finished"):
        run_eval.eval_row(
            job, make_detail(finished_at=None), run_eval.RunTally(), hidden(1, 0), "a"
        )
    with pytest.raises(ValueError, match="no test"):
        run_eval.eval_row(job, make_detail(), run_eval.RunTally(), hidden(0, 0), "a")


# --- charts ----------------------------------------------------------------------------------


def test_summarize_means_per_mode_in_mode_order() -> None:
    rows = [
        make_row(
            mode="team-1-engineer", hidden_passed=4, hidden_failed=0, cost_usd=0.2, fix_rounds=0
        ),
        make_row(mode="team", hidden_passed=1, hidden_failed=1, cost_usd=1.0, fix_rounds=1),
        make_row(mode="team", hidden_passed=3, hidden_failed=0, cost_usd=2.0, fix_rounds=2),
    ]
    assert charts.summarize(rows) == [
        charts.ModeSummary(
            mode="team",
            runs=2,
            pass_rate=75.0,
            cost_usd=1.5,
            green_runs=2,
            fix_rounds_to_green=1.5,
        ),
        charts.ModeSummary(
            mode="team-1-engineer",
            runs=1,
            pass_rate=100.0,
            cost_usd=0.2,
            green_runs=1,
            fix_rounds_to_green=0.0,
        ),
    ]


def test_pass_rate_comes_from_the_raw_counts_not_the_rounded_column() -> None:
    # 47 of 119 is 39.4958%; a column rounded to 0.395 would make the label 40%.
    row = make_row(hidden_passed=47, hidden_failed=72, hidden_pass_rate=0.395)
    (summary,) = charts.summarize([row])
    assert summary.pass_rate == pytest.approx(100 * 47 / 119)
    assert charts.bar_values([summary], "pass_rate") == ([summary.pass_rate], ["39%"])


def test_fix_rounds_to_green_counts_only_green_runs() -> None:
    rows = [
        make_row(tests_green=True, fix_rounds=1),
        make_row(tests_green=False, fix_rounds=3),
        make_row(mode="single-agent", tests_green=False, fix_rounds=2),
    ]
    team, single = charts.summarize(rows)
    assert (team.green_runs, team.fix_rounds_to_green) == (1, 1.0)
    assert (single.green_runs, single.fix_rounds_to_green) == (0, None)
    heights, labels = charts.bar_values([team, single], "fix_rounds_to_green")
    assert heights == [1.0, 0.0]
    assert labels == ["1.0\n(1 green run)", "no green run"]


def test_bar_values_labels_cost_and_refuses_unknown_fields() -> None:
    (summary,) = charts.summarize([make_row(cost_usd=0.456), make_row(cost_usd=1.0)])
    assert charts.bar_values([summary], "cost_usd") == ([0.728], ["$0.73"])
    with pytest.raises(ValueError, match="Unknown chart field"):
        charts.bar_values([summary], "tokens")


def test_summarize_keeps_modes_not_in_the_list_after_the_known_ones() -> None:
    rows = [make_row(mode="zeta"), make_row(mode="alpha"), make_row(mode="team")]
    assert [summary.mode for summary in charts.summarize(rows)] == ["team", "alpha", "zeta"]


def test_charts_name_existing_summary_fields() -> None:
    fields = set(charts.ModeSummary.__dataclass_fields__)
    assert {chart.field for chart in charts.CHARTS} <= fields
    assert [chart.file_name for chart in charts.CHARTS] == [
        "pass_rate.png",
        "cost.png",
        "fix_rounds.png",
    ]
