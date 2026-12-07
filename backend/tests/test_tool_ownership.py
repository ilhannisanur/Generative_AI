import uuid
from collections.abc import Iterator

import docker
import pytest

from app.config import get_settings
from app.sandbox.container import Sandbox, volume_name
from app.tools.workspace import ToolContext, execute_tool

pytestmark = [pytest.mark.anyio, pytest.mark.docker]


@pytest.fixture
def sandbox() -> Iterator[Sandbox]:
    client = docker.from_env()
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        yield box
    finally:
        box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


def _ctx(sandbox: Sandbox, *owned: str) -> ToolContext:
    return ToolContext(sandbox=sandbox, owned_files=frozenset(owned))


def _cat(sandbox: Sandbox, path: str) -> str:
    result = sandbox.exec(f"cat {path}", timeout_s=30, max_output_bytes=4096)
    return result.stdout if result.exit_code == 0 else "<missing>"


def _write(path: str, content: str) -> dict[str, str]:
    return {"path": path, "content": content}


async def test_owned_paths_can_be_written_in_any_spelling(sandbox: Sandbox) -> None:
    ctx = _ctx(sandbox, "src/calc.py", "./README.md")
    for spelling in ("src/calc.py", "./src/calc.py", "/workspace/src/calc.py", "src/x/../calc.py"):
        result = await execute_tool("write_file", _write(spelling, spelling), ctx)
        assert not result.is_error, result.text
        assert _cat(sandbox, "src/calc.py") == spelling

    # An owned file listed as "./README.md" matches the plain spelling too.
    assert not (await execute_tool("write_file", _write("README.md", "hi\n"), ctx)).is_error

    edit = {"path": "/workspace/src/calc.py", "old_text": "calc", "new_text": "calculator"}
    result = await execute_tool("edit_file", edit, ctx)
    assert not result.is_error, result.text


async def test_other_paths_are_rejected_with_the_allowed_files(sandbox: Sandbox) -> None:
    sandbox.exec("mkdir -p src && echo 'x = 1' > src/other.py", 30, 4096)
    ctx = _ctx(sandbox, "src/calc.py", "tests/test_calc.py")

    write = await execute_tool("write_file", _write("src/new.py", "y = 2\n"), ctx)
    edit = await execute_tool(
        "edit_file", {"path": "./src/other.py", "old_text": "x = 1", "new_text": "x = 2"}, ctx
    )

    for result, name in ((write, "src/new.py"), (edit, "src/other.py")):
        assert result.is_error
        assert result.text.startswith(f"{name} is not one of your task's files.")
        assert "src/calc.py, tests/test_calc.py" in result.text
        assert "notes of your task result" in result.text
    assert _cat(sandbox, "src/new.py") == "<missing>"
    assert _cat(sandbox, "src/other.py") == "x = 1\n"


async def test_task_without_files_cannot_write(sandbox: Sandbox) -> None:
    result = await execute_tool("write_file", _write("a.py", ""), _ctx(sandbox))
    assert result.is_error
    assert "Your task owns no files" in result.text


async def test_no_ownership_allows_any_path(sandbox: Sandbox) -> None:
    ctx = ToolContext(sandbox=sandbox, owned_files=None)
    assert not (await execute_tool("write_file", _write("any/where.py", "z = 3\n"), ctx)).is_error
    assert _cat(sandbox, "any/where.py") == "z = 3\n"


async def test_reading_is_never_restricted(sandbox: Sandbox) -> None:
    sandbox.exec("echo 'shared' > shared.py", 30, 4096)
    ctx = _ctx(sandbox, "mine.py")
    read = await execute_tool(
        "read_file", {"path": "shared.py", "start_line": None, "end_line": None}, ctx
    )
    assert not read.is_error
    assert "shared" in read.text
