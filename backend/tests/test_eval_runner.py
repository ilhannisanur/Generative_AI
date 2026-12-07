"""Tests for eval/run_eval.py and eval/charts.py that need neither Claude nor Docker."""

import importlib
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.sandbox.testrun import TestRun
from app.schemas.artifacts import Task, TestReport
from app.schemas.events import AgentRef, Event
from app.schemas.run import RunDetail, RunSettings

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


def test_modes_set_the_number_of_parallel_engineers() -> None:
    team = run_eval.run_create("word_freq", "team", 5.0, 3)
    single = run_eval.run_create("word_freq", "team-1-engineer", 5.0, 3)
    assert team.settings.max_parallel_engineers == 2
    assert single.settings.max_parallel_engineers == 1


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
    job = run_eval.Job("word_freq", "team", 2)
    row = run_eval.eval_row(job, make_detail(), events, hidden(7, 3))
    assert row == make_row(
        repeat=2,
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
    row = run_eval.eval_row(run_eval.Job("word_freq", "team", 1), detail, [], hidden(0, 4))
    assert row.status == "failed"
    assert row.failure_reason == "The spending limit was reached."
    assert row.hidden_pass_rate == 0.0
    assert not row.tests_green
    assert row.fix_rounds == 0
    assert row.input_tokens == row.output_tokens == row.human_interventions == 0


def test_eval_row_without_tasks_or_test_report() -> None:
    detail = make_detail(status="failed", tasks=[], test_report=None)
    row = run_eval.eval_row(run_eval.Job("word_freq", "team", 1), detail, [], hidden(0, 1))
    assert row.fix_rounds == 0
    assert not row.tests_green


def test_eval_row_refuses_an_unfinished_run_or_no_hidden_tests() -> None:
    job = run_eval.Job("word_freq", "team", 1)
    with pytest.raises(ValueError, match="not finished"):
        run_eval.eval_row(job, make_detail(finished_at=None), [], hidden(1, 0))
    with pytest.raises(ValueError, match="no test"):
        run_eval.eval_row(job, make_detail(), [], hidden(0, 0))


# --- charts ----------------------------------------------------------------------------------


def test_summarize_means_per_mode_in_mode_order() -> None:
    rows = [
        make_row(mode="team-1-engineer", hidden_pass_rate=1.0, cost_usd=0.2, fix_rounds=0),
        make_row(mode="team", hidden_pass_rate=0.5, cost_usd=1.0, fix_rounds=1),
        make_row(mode="team", hidden_pass_rate=1.0, cost_usd=2.0, fix_rounds=2),
    ]
    assert charts.summarize(rows) == [
        charts.ModeSummary(mode="team", runs=2, pass_rate=75.0, cost_usd=1.5, fix_rounds=1.5),
        charts.ModeSummary(
            mode="team-1-engineer", runs=1, pass_rate=100.0, cost_usd=0.2, fix_rounds=0.0
        ),
    ]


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
