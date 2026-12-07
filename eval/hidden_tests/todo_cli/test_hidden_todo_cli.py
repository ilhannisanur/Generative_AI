"""Hidden acceptance tests for the todo CLI spec. Run from the workspace root."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path.cwd() / "todo.py"


@pytest.fixture
def todo_file(tmp_path: Path) -> Path:
    return tmp_path / "tasks.json"


def todo(todo_file: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "TODO_FILE": str(todo_file)}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=todo_file.parent,
        timeout=30,
    )


def ok(todo_file: Path, *args: str) -> str:
    result = todo(todo_file, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_list_without_tasks(todo_file: Path) -> None:
    assert ok(todo_file, "list") == "No tasks.\n"


def test_add_assigns_increasing_ids(todo_file: Path) -> None:
    assert ok(todo_file, "add", "Buy", "milk") == "Added task 1: Buy milk\n"
    assert ok(todo_file, "add", "Write report") == "Added task 2: Write report\n"
    assert ok(todo_file, "list") == "1. [ ] Buy milk\n2. [ ] Write report\n"


def test_tasks_are_saved_as_json(todo_file: Path) -> None:
    ok(todo_file, "add", "Persist me")
    assert todo_file.exists()
    json.loads(todo_file.read_text(encoding="utf-8"))
    assert ok(todo_file, "list") == "1. [ ] Persist me\n"


def test_done_marks_task(todo_file: Path) -> None:
    ok(todo_file, "add", "a")
    ok(todo_file, "add", "b")
    assert ok(todo_file, "done", "2") == "Completed task 2\n"
    assert ok(todo_file, "list") == "1. [ ] a\n2. [x] b\n"


def test_remove_deletes_task_and_ids_are_not_reused(todo_file: Path) -> None:
    ok(todo_file, "add", "a")
    ok(todo_file, "add", "b")
    assert ok(todo_file, "remove", "2") == "Removed task 2\n"
    assert ok(todo_file, "add", "c") == "Added task 3: c\n"
    assert ok(todo_file, "list") == "1. [ ] a\n3. [ ] c\n"


def test_clear_removes_done_tasks(todo_file: Path) -> None:
    for text in ("a", "b", "c"):
        ok(todo_file, "add", text)
    ok(todo_file, "done", "1")
    ok(todo_file, "done", "3")
    assert ok(todo_file, "clear") == "Cleared 2 completed tasks\n"
    assert ok(todo_file, "list") == "2. [ ] b\n"
    assert ok(todo_file, "clear") == "Cleared 0 completed tasks\n"


@pytest.mark.parametrize("command", ["done", "remove"])
def test_unknown_id_is_an_error(todo_file: Path, command: str) -> None:
    ok(todo_file, "add", "a")
    result = todo(todo_file, command, "7")
    assert result.returncode == 1
    assert result.stderr.strip() == "Error: no task with id 7"
    assert ok(todo_file, "list") == "1. [ ] a\n"


@pytest.mark.parametrize("args", [("frobnicate",), ("done",), ("done", "abc"), ()])
def test_bad_usage_exits_non_zero(todo_file: Path, args: tuple[str, ...]) -> None:
    assert todo(todo_file, *args).returncode != 0


def test_default_file_is_todo_json_in_current_directory(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if key != "TODO_FILE"}
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "add", "local"],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "todo.json").exists()
