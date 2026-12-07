"""The orchestrator's decisions, as pure functions: no I/O, no clock, no randomness.

The run loop in `run.py` does the I/O and asks these functions what happens next: which
phase follows, which fix tasks a failed test run or a review produces, and when the
iteration cap stops the run.
"""

import re
from collections.abc import Iterable

from app.orchestrator.scheduler import normalize_path
from app.sandbox.testrun import TestFailureDetail, TestRun, cap_bytes
from app.schemas.artifacts import (
    Design,
    Review,
    ReviewComment,
    Task,
    TaskSource,
    TestFailure,
    TestReport,
)
from app.schemas.run import RunPhase

# How much of each failure or comment goes into a fix task's description.
DETAIL_LIMIT_BYTES = 1536
MAX_DETAILS_PER_TASK = 20
# How many still-failing items the iteration-cap reason names.
MAX_ITEMS_IN_REASON = 5
REASON_ITEM_LIMIT_BYTES = 200

SERIOUS_SEVERITIES = ("blocker", "major")


def tasks_from_design(design: Design) -> list[Task]:
    """The Design's planned tasks as pending build tasks of the first iteration."""
    return [
        Task(
            id=plan.id,
            title=plan.title,
            description=plan.description,
            owned_files=plan.owned_files,
            depends_on=plan.depends_on,
            status="pending",
            kind="build",
            source="design",
            iteration=0,
        )
        for plan in design.tasks
    ]


def next_phase(phase: RunPhase, *, tests_passed: bool = False, approved: bool = False) -> RunPhase:
    """The phase after `phase`. TEST goes on to REVIEW only when the tests passed, REVIEW to
    DONE only when the review approved; otherwise both go back to BUILD for fixes.
    """
    match phase:
        case "spec":
            return "design"
        case "design":
            return "build"
        case "build":
            return "test"
        case "test":
            return "review" if tests_passed else "build"
        case "review":
            return "done" if approved else "build"
        case "done":
            raise ValueError("A finished run has no next phase")


def iteration_cap_reason(
    next_iteration: int, max_iterations: int, still_failing: list[str]
) -> str | None:
    """Why the run stops, when starting fix round `next_iteration` would pass the cap.

    Iteration 0 is the first build; each round of fixes adds one. A run gets
    `max_iterations` build, test and review rounds in total. Returns None while another
    round is allowed.
    """
    if next_iteration < max_iterations:
        return None
    rounds = "round" if max_iterations == 1 else "rounds"
    named = [
        cap_bytes(item, REASON_ITEM_LIMIT_BYTES) for item in still_failing[:MAX_ITEMS_IN_REASON]
    ]
    more = len(still_failing) - len(named)
    if more > 0:
        named.append(f"and {more} more")
    return (
        f"The run stopped after {max_iterations} {rounds} of building, testing and reviewing "
        f"without getting everything right. Still failing: {'; '.join(named)}."
    )


def failing_tests(report: TestReport) -> list[str]:
    """What is still failing in a test report, in words, for the iteration-cap reason."""
    return [f"the test {failure.test}" for failure in report.failures]


def requested_changes(review: Review) -> list[str]:
    """The review comments that must be fixed, in words, for the iteration-cap reason."""
    return [
        f"the review comment on {_location(comment)}: {comment.text}"
        for comment in _serious(review)
    ]


# --- ground truth for the test phase --------------------------------------------------------


def ground_truth_report(test_run: TestRun, qa_report: TestReport, tasks: list[Task]) -> TestReport:
    """The test report the run goes by: the orchestrator's own run of the test command.

    QA's report only says which tasks each failure belongs to. A failure QA did not report
    is matched to the tasks whose files it mentions. One that matches nothing gets no
    related tasks, and `fix_tasks_from_report` gives it to every task.
    """
    known = {task.id for task in tasks}
    failures = [
        TestFailure(
            test=detail.test,
            message=detail.message,
            related_task_ids=_related_tasks(detail, qa_report, tasks, known),
        )
        for detail in test_run.failures
    ]
    return TestReport(
        command=test_run.command,
        exit_code=test_run.exit_code,
        passed=test_run.passed,
        failed=test_run.failed,
        failures=failures,
    )


def _same_test(ours: str, theirs: str) -> bool:
    """Runners and QA name tests differently (`tests/t.py::test_a` or `test_a`)."""
    ours, theirs = ours.strip(), theirs.strip()
    if not ours or not theirs:
        return False
    return ours == theirs or ours.endswith(f"::{theirs}") or theirs.endswith(f"::{ours}")


def _mentions(text: str, path: str) -> bool:
    """Whether `text` names the workspace file `path` (not just a longer name ending in it)."""
    return re.search(rf"(?<![\w.-]){re.escape(path)}(?![\w.-])", text) is not None


def _related_tasks(
    detail: TestFailureDetail, qa_report: TestReport, tasks: list[Task], known: set[str]
) -> list[str]:
    for failure in qa_report.failures:
        if _same_test(detail.test, failure.test):
            related = [task_id for task_id in failure.related_task_ids if task_id in known]
            if related:
                return sorted(set(related))
    text = f"{detail.test}\n{detail.message}"
    return sorted(
        {
            task.id
            for task in tasks
            if any(_mentions(text, normalize_path(path)) for path in task.owned_files)
        }
    )


# --- fix tasks -----------------------------------------------------------------------------


def fix_tasks_from_report(report: TestReport, tasks: list[Task], iteration: int) -> list[Task]:
    """One fix task per group of failures that belong to the same tasks.

    Each fix task owns the files of the tasks it fixes. A failure that belongs to no task
    goes to a fix task that owns every task's files.
    """
    by_id = {task.id: task for task in tasks}
    groups: dict[tuple[str, ...], list[TestFailure]] = {}
    for failure in report.failures:
        related = tuple(
            sorted({task_id for task_id in failure.related_task_ids if task_id in by_id})
        )
        groups.setdefault(related or tuple(sorted(by_id)), []).append(failure)

    fixes = []
    for number, (task_ids, failures) in enumerate(groups.items(), start=1):
        related_tasks = [by_id[task_id] for task_id in task_ids]
        details = [
            f"- {failure.test}\n{_indent(cap_bytes(failure.message.strip(), DETAIL_LIMIT_BYTES))}"
            for failure in failures
        ]
        description = (
            f"These tests fail when the test command `{report.command}` runs. Fix the code so "
            "they pass. Change a test only when you own it and it contradicts the "
            "specification.\n\n" + _limited(details)
        )
        fixes.append(
            _fix_task(
                iteration,
                number,
                title=f"Fix failing tests in {_titles(related_tasks)}",
                description=description,
                owned_files=_files(related_tasks),
                source="test_failure",
            )
        )
    return fixes


def fix_tasks_from_review(review: Review, tasks: list[Task], iteration: int) -> list[Task]:
    """One fix task per group of blocker and major comments on the same tasks' files.

    Each fix task owns the files of the tasks that own the commented files. A comment on a
    file no task owns goes to a fix task that owns just that file.
    """
    owners: dict[str, list[Task]] = {}
    for task in tasks:
        for path in task.owned_files:
            owners.setdefault(normalize_path(path), []).append(task)

    groups: dict[tuple[str, ...], tuple[list[Task], list[str], list[ReviewComment]]] = {}
    for comment in _serious(review):
        path = normalize_path(comment.file)
        owning = owners.get(path, [])
        key = tuple(sorted({task.id for task in owning})) if owning else (f"file:{path}",)
        files = _files(owning) if owning else [path]
        group = groups.setdefault(key, (owning, files, []))
        group[2].append(comment)

    fixes = []
    for number, (owning, files, comments) in enumerate(groups.values(), start=1):
        details = [
            f"- {_location(comment)} ({comment.severity}): "
            f"{cap_bytes(comment.text.strip(), DETAIL_LIMIT_BYTES)}"
            for comment in comments
        ]
        description = (
            "The reviewer asked for these changes before the project can ship. Make each "
            "one, and keep the tests passing.\n\n" + _limited(details)
        )
        subject = _titles(owning) if owning else files[0]
        fixes.append(
            _fix_task(
                iteration,
                number,
                title=f"Address review comments on {subject}",
                description=description,
                owned_files=files,
                source="review",
            )
        )
    return fixes


def _fix_task(
    iteration: int,
    number: int,
    *,
    title: str,
    description: str,
    owned_files: list[str],
    source: TaskSource,
) -> Task:
    return Task(
        id=f"F{iteration}-{number}",
        title=title,
        description=description,
        owned_files=owned_files,
        depends_on=[],
        status="pending",
        kind="fix",
        source=source,
        iteration=iteration,
    )


def _serious(review: Review) -> list[ReviewComment]:
    return [comment for comment in review.comments if comment.severity in SERIOUS_SEVERITIES]


def _location(comment: ReviewComment) -> str:
    return comment.file if comment.line is None else f"{comment.file} line {comment.line}"


def _files(tasks: Iterable[Task]) -> list[str]:
    return sorted({normalize_path(path) for task in tasks for path in task.owned_files})


def _titles(tasks: list[Task]) -> str:
    return ", ".join(f'"{task.title}"' for task in tasks)


def _indent(text: str) -> str:
    return "\n".join(f"  {line}" for line in text.splitlines())


def _limited(details: list[str]) -> str:
    shown = details[:MAX_DETAILS_PER_TASK]
    more = len(details) - len(shown)
    if more > 0:
        shown.append(f"- and {more} more")
    return "\n".join(shown)
