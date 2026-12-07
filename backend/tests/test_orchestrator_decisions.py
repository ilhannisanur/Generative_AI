import pytest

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
from app.sandbox.testrun import TestFailureDetail, TestRun
from app.schemas.artifacts import (
    Design,
    Review,
    ReviewComment,
    Task,
    TaskPlan,
    TestFailure,
    TestReport,
)


def _task(task_id: str, owned: list[str], **changes: object) -> Task:
    data: dict[str, object] = {
        "id": task_id,
        "title": f"Build {task_id}",
        "description": "",
        "owned_files": owned,
        "depends_on": [],
        "status": "done",
        "kind": "build",
        "source": "design",
        "iteration": 0,
    }
    data.update(changes)
    return Task.model_validate(data)


TASKS = [
    _task("T1", ["calc.py", "./test_calc.py"]),
    _task("T2", ["cli.py"]),
    _task("T3", ["README.md"]),
]


def _report(*failures: TestFailure) -> TestReport:
    return TestReport(
        command="python -m pytest -q",
        exit_code=1 if failures else 0,
        passed=3,
        failed=len(failures),
        failures=list(failures),
    )


def _failure(test: str, related: list[str], message: str = "assert 1 == 2") -> TestFailure:
    return TestFailure(test=test, message=message, related_task_ids=related)


# --- phases ----------------------------------------------------------------------------------


def test_next_phase_follows_the_lifecycle() -> None:
    assert next_phase("spec") == "design"
    assert next_phase("design") == "build"
    assert next_phase("build") == "test"
    assert next_phase("test", tests_passed=True) == "review"
    assert next_phase("test", tests_passed=False) == "build"
    assert next_phase("review", approved=True) == "done"
    assert next_phase("review", approved=False) == "build"
    with pytest.raises(ValueError, match="no next phase"):
        next_phase("done")


def test_tasks_from_design_are_pending_build_tasks() -> None:
    design = Design(
        stack="Python",
        file_tree=["calc.py"],
        interfaces=[],
        test_command="pytest",
        tasks=[
            TaskPlan(id="T1", title="Calc", description="d", owned_files=["calc.py"], depends_on=[])
        ],
    )
    (task,) = tasks_from_design(design)
    assert task.model_dump() == {
        "id": "T1",
        "title": "Calc",
        "description": "d",
        "owned_files": ["calc.py"],
        "depends_on": [],
        "status": "pending",
        "kind": "build",
        "source": "design",
        "iteration": 0,
    }


# --- the iteration cap -----------------------------------------------------------------------


def test_iteration_cap_allows_rounds_below_the_cap() -> None:
    assert iteration_cap_reason(1, 3, ["the test a"]) is None
    assert iteration_cap_reason(2, 3, ["the test a"]) is None


def test_iteration_cap_reason_names_what_still_fails() -> None:
    reason = iteration_cap_reason(3, 3, ["the test a", "the test b"])
    assert reason is not None
    assert "3 rounds" in reason
    assert "the test a; the test b" in reason


def test_iteration_cap_reason_shortens_a_long_list() -> None:
    reason = iteration_cap_reason(1, 1, [f"the test t{n}" for n in range(8)])
    assert reason is not None
    assert "1 round " in reason
    assert "the test t4" in reason
    assert "the test t5" not in reason
    assert "and 3 more" in reason


def test_still_failing_descriptions() -> None:
    assert failing_tests(_report(_failure("test_calc.py::test_add", ["T1"]))) == [
        "the test test_calc.py::test_add"
    ]
    review = Review(
        verdict="request_changes",
        comments=[
            ReviewComment(file="calc.py", line=3, text="Handle zero.", severity="major"),
            ReviewComment(file="cli.py", line=None, text="Style.", severity="minor"),
        ],
    )
    assert requested_changes(review) == ["the review comment on calc.py line 3: Handle zero."]


# --- the ground-truth test report ------------------------------------------------------------


def _run(*details: TestFailureDetail, exit_code: int = 1) -> TestRun:
    return TestRun(
        command="python -m pytest -q",
        exit_code=exit_code,
        passed=2,
        failed=len(details),
        failures=list(details),
        output="",
    )


def test_ground_truth_report_fails_even_when_qa_reported_green() -> None:
    test_run = _run(TestFailureDetail("test_calc::test_add", "AssertionError"))
    report = ground_truth_report(test_run, _report(), TASKS)
    assert report.failed == 1
    assert report.exit_code == 1
    assert report.failures[0].test == "test_calc::test_add"


def test_ground_truth_report_takes_related_tasks_from_matching_qa_failures() -> None:
    test_run = _run(TestFailureDetail("tests.test_cli::test_help", "boom"))
    qa = _report(_failure("test_help", ["T2", "T9"]))
    report = ground_truth_report(test_run, qa, TASKS)
    assert report.failures[0].related_task_ids == ["T2"]


def test_ground_truth_report_relates_failures_by_the_files_they_mention() -> None:
    test_run = _run(
        TestFailureDetail("test_x::test_a", "test_calc.py:3: in test_a\ncalc.py:2: ValueError"),
        TestFailureDetail("test_x::test_b", "tests/other_calc.py failed"),
    )
    report = ground_truth_report(test_run, _report(), TASKS)
    assert report.failures[0].related_task_ids == ["T1"]
    # other_calc.py is not calc.py, so nothing matches.
    assert report.failures[1].related_task_ids == []


# --- fix tasks -------------------------------------------------------------------------------


def test_fix_tasks_from_report_group_failures_by_task() -> None:
    report = _report(
        _failure("test_a", ["T1"]),
        _failure("test_b", ["T1"]),
        _failure("test_c", ["T2", "T1"]),
    )
    first, second = fix_tasks_from_report(report, TASKS, iteration=2)

    assert first.id == "F2-1"
    assert first.owned_files == ["calc.py", "test_calc.py"]
    assert "test_a" in first.description and "test_b" in first.description
    assert (first.kind, first.source, first.iteration, first.status) == (
        "fix",
        "test_failure",
        2,
        "pending",
    )
    assert first.depends_on == []

    assert second.id == "F2-2"
    assert second.owned_files == ["calc.py", "cli.py", "test_calc.py"]
    assert "test_c" in second.description


def test_fix_tasks_from_report_give_unrelated_failures_every_file() -> None:
    (fix,) = fix_tasks_from_report(_report(_failure("(test run)", [])), TASKS, iteration=1)
    assert fix.owned_files == ["README.md", "calc.py", "cli.py", "test_calc.py"]


def test_fix_tasks_from_report_ignore_unknown_task_ids() -> None:
    (fix,) = fix_tasks_from_report(_report(_failure("test_a", ["T9", "T2"])), TASKS, iteration=1)
    assert fix.owned_files == ["cli.py"]


def test_fix_tasks_from_report_list_a_bounded_number_of_failures() -> None:
    report = _report(*[_failure(f"test_{n}", ["T1"]) for n in range(25)])
    (fix,) = fix_tasks_from_report(report, TASKS, iteration=1)
    assert "test_19" in fix.description
    assert "test_20" not in fix.description
    assert "and 5 more" in fix.description


def test_fix_tasks_from_review_cover_only_blocker_and_major_comments() -> None:
    review = Review(
        verdict="request_changes",
        comments=[
            ReviewComment(
                file="./calc.py", line=4, text="Divide by zero crashes.", severity="blocker"
            ),
            ReviewComment(file="test_calc.py", line=None, text="Test AC3.", severity="major"),
            ReviewComment(file="cli.py", line=1, text="Rename.", severity="minor"),
            ReviewComment(file="setup.cfg", line=None, text="Remove it.", severity="major"),
        ],
    )
    owned, unowned = fix_tasks_from_review(review, TASKS, iteration=1)

    assert owned.id == "F1-1"
    assert owned.owned_files == ["calc.py", "test_calc.py"]
    assert owned.source == "review"
    assert "calc.py line 4 (blocker): Divide by zero crashes." in owned.description
    assert "Test AC3." in owned.description
    assert "Rename." not in owned.description

    assert unowned.id == "F1-2"
    assert unowned.owned_files == ["setup.cfg"]
    assert "setup.cfg" in unowned.title
