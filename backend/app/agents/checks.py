"""Checks on deliverables beyond their schema.

Each check returns a message for the agent when the deliverable is not acceptable, None
when it is. The agent loop sends the message back so the agent can fix and resubmit.
"""

import posixpath
from collections import Counter

from pydantic import BaseModel

from app.sandbox.testrun import _runner_argv
from app.schemas.artifacts import Design, Review, Spec, TestReport

# The test command runs as one argv, not through a shell, so these would break it.
SHELL_OPERATORS = ("&&", "||", ";", "|", ">", "<", "`", "$(")


def _result(problems: list[str]) -> str | None:
    if not problems:
        return None
    return "Fix these problems and submit again:\n" + "\n".join(f"- {p}" for p in problems)


def _duplicates(values: list[str]) -> list[str]:
    return sorted(value for value, count in Counter(values).items() if count > 1)


def _normalized(path: str) -> str:
    return posixpath.normpath(path.strip()).removeprefix("./")


def check_spec(deliverable: BaseModel) -> str | None:
    assert isinstance(deliverable, Spec)
    problems = []
    if not deliverable.user_stories:
        problems.append("Add at least one user story.")
    if not deliverable.acceptance_criteria:
        problems.append("Add at least one acceptance criterion.")
    ids = [criterion.id for criterion in deliverable.acceptance_criteria]
    if duplicates := _duplicates(ids):
        problems.append(
            f"Acceptance criterion ids must be unique; repeated: {', '.join(duplicates)}."
        )
    if any(not criterion.text.strip() for criterion in deliverable.acceptance_criteria):
        problems.append("Every acceptance criterion needs a text.")
    return _result(problems)


def _cycle(tasks: dict[str, list[str]]) -> list[str] | None:
    """A dependency cycle as a list of task ids (first id repeated at the end), or None."""
    visiting: list[str] = []
    done: set[str] = set()

    def visit(task_id: str) -> list[str] | None:
        if task_id in done:
            return None
        if task_id in visiting:
            return [*visiting[visiting.index(task_id) :], task_id]
        visiting.append(task_id)
        for dependency in tasks[task_id]:
            if dependency in tasks and (cycle := visit(dependency)):
                return cycle
        visiting.pop()
        done.add(task_id)
        return None

    for task_id in tasks:
        if cycle := visit(task_id):
            return cycle
    return None


def check_design(deliverable: BaseModel) -> str | None:
    assert isinstance(deliverable, Design)
    problems = []

    operators = [op for op in SHELL_OPERATORS if op in deliverable.test_command]
    if not deliverable.test_command.strip():
        problems.append("test_command is empty. Give the command that runs the whole test suite.")
    elif operators:
        problems.append(
            f"test_command contains shell operators ({' '.join(operators)}). It is run as one "
            "plain command: give only the pytest or `node --test` call."
        )
    else:
        try:
            _runner_argv(deliverable.test_command)
        except ValueError as error:
            problems.append(str(error))

    if not deliverable.tasks:
        problems.append("Add at least one task.")
    ids = [task.id for task in deliverable.tasks]
    if duplicates := _duplicates(ids):
        problems.append(f"Task ids must be unique; repeated: {', '.join(duplicates)}.")

    known = set(ids)
    for task in deliverable.tasks:
        if task.id in task.depends_on:
            problems.append(f"Task {task.id} depends on itself.")
        missing = [dependency for dependency in task.depends_on if dependency not in known]
        if missing:
            problems.append(f"Task {task.id} depends on unknown tasks: {', '.join(missing)}.")

    graph = {task.id: task.depends_on for task in deliverable.tasks}
    if not duplicates and (cycle := _cycle(graph)):
        problems.append(f"The task dependencies form a cycle: {' -> '.join(cycle)}.")

    tree = {_normalized(path) for path in deliverable.file_tree}
    for task in deliverable.tasks:
        if not task.owned_files:
            problems.append(f"Task {task.id} owns no files. List the files it creates or changes.")
        outside = [path for path in task.owned_files if _normalized(path) not in tree]
        if outside:
            problems.append(
                f"Task {task.id} owns files that are not in file_tree: {', '.join(outside)}. "
                "Add them to file_tree or fix the paths."
            )
    return _result(problems)


def check_test_report(deliverable: BaseModel) -> str | None:
    assert isinstance(deliverable, TestReport)
    problems = []
    if deliverable.failed > 0 and not deliverable.failures:
        problems.append(f"failed is {deliverable.failed} but failures is empty. List each failure.")
    if len(deliverable.failures) > deliverable.failed:
        problems.append(
            f"failures lists {len(deliverable.failures)} entries but failed is "
            f"{deliverable.failed}. Make failed count every failure."
        )
    if deliverable.exit_code != 0 and not deliverable.failures:
        problems.append(
            f"The test command exited with {deliverable.exit_code} but no failure explains it. "
            "Report what went wrong as a failure."
        )
    if deliverable.exit_code == 0 and deliverable.failed > 0:
        problems.append("The test command exited with 0, so failed must be 0.")
    return _result(problems)


def check_review(deliverable: BaseModel) -> str | None:
    assert isinstance(deliverable, Review)
    serious = [c for c in deliverable.comments if c.severity in ("blocker", "major")]
    if deliverable.verdict == "approve" and serious:
        return _result(
            [
                f"The verdict is approve, but {len(serious)} comment(s) are blocker or major. "
                "Use request_changes, or lower the severity of comments that need no fix."
            ]
        )
    if deliverable.verdict == "request_changes" and not serious:
        return _result(
            [
                "The verdict is request_changes, but no comment is blocker or major. "
                "Approve, or mark the comments that must be fixed as blocker or major."
            ]
        )
    return None
