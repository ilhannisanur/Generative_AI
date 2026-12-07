import asyncio
import hashlib
import json
import uuid
from collections.abc import Iterator
from typing import Any

import docker
import pytest

from app.config import get_settings
from app.llm.loop import ToolOutput
from app.sandbox.container import Sandbox, volume_name
from app.tools import OUTPUT_LIMIT_BYTES, ToolContext, execute_tool, tool_definitions
from app.tools.workspace import ToolError, cap_text, count_occurrences, workspace_path
from tests.test_schemas import _object_schemas

ALL_TOOLS = ["list_dir", "read_file", "write_file", "edit_file", "search", "run_command"]
# The cap plus the truncation marker.
MAX_RESULT_BYTES = OUTPUT_LIMIT_BYTES + 64


# --- pure logic ------------------------------------------------------------------------


def test_cap_text_keeps_short_text() -> None:
    assert cap_text("hello", limit=10) == "hello"


def test_cap_text_keeps_head_and_tail_with_marker() -> None:
    assert cap_text("0123456789abcdef", limit=8) == "0123\n[... 8 bytes omitted ...]\ncdef"


def test_cap_text_counts_bytes_not_characters() -> None:
    capped = cap_text("ş" * 100, limit=20)
    assert "[... 180 bytes omitted ...]" in capped
    assert capped.startswith("ş" * 5)


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("app.py", "/workspace/app.py"),
        ("./src/../app.py", "/workspace/app.py"),
        (".", "/workspace"),
        ("/workspace/src/a.py", "/workspace/src/a.py"),
    ],
)
def test_workspace_path_accepts_paths_inside(path: str, expected: str) -> None:
    assert workspace_path(path) == expected


@pytest.mark.parametrize("path", ["../etc/passwd", "/etc/passwd", "src/../../x", "/workspacex", ""])
def test_workspace_path_rejects_paths_outside(path: str) -> None:
    with pytest.raises(ToolError):
        workspace_path(path)


def test_count_occurrences_counts_overlapping_matches() -> None:
    assert count_occurrences("aaa", "aa") == 2
    assert count_occurrences("abc", "x") == 0


def test_tool_definitions_are_strict_compatible_and_byte_stable() -> None:
    definitions = tool_definitions(ALL_TOOLS)
    assert [d["name"] for d in definitions] == ALL_TOOLS
    for definition in definitions:
        assert set(definition) == {"name", "description", "input_schema"}
        schema = dict(definition["input_schema"])
        for obj in _object_schemas(schema):
            assert obj["additionalProperties"] is False, definition["name"]
            assert set(obj.get("required", [])) == set(obj["properties"]), definition["name"]
    assert json.dumps(definitions) == json.dumps(tool_definitions(ALL_TOOLS))


def test_tool_definitions_reject_unknown_names() -> None:
    with pytest.raises(ValueError, match="submit_spec"):
        tool_definitions(["read_file", "submit_spec"])


# --- in the sandbox --------------------------------------------------------------------


@pytest.fixture
def ctx() -> Iterator[ToolContext]:
    client = docker.from_env()
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        yield ToolContext(sandbox=box, owned_files=None)
    finally:
        box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


def call(ctx: ToolContext, name: str, **tool_input: Any) -> ToolOutput:
    output = asyncio.run(execute_tool(name, tool_input, ctx))
    assert len(output.text.encode()) <= MAX_RESULT_BYTES
    return output


def shell(ctx: ToolContext, command: str) -> str:
    result = ctx.sandbox.exec(command, timeout_s=30, max_output_bytes=65536)
    assert result.exit_code == 0, result.stderr
    return result.stdout


def write(ctx: ToolContext, path: str, content: str) -> None:
    output = call(ctx, "write_file", path=path, content=content)
    assert not output.is_error, output.text


@pytest.mark.docker
def test_write_then_read_round_trips_shell_metacharacters(ctx: ToolContext) -> None:
    content = "x = '$(touch /workspace/pwned)' \"`id`\" \\n ; rm -rf / && ş€\n\tend\n"
    output = call(ctx, "write_file", path="src/pkg/app.py", content=content)
    size = len(content.encode())
    assert output == ToolOutput(f"Wrote {size} bytes to src/pkg/app.py.", is_error=False)
    assert call(ctx, "read_file", path="src/pkg/app.py", start_line=None, end_line=None) == (
        ToolOutput(content, is_error=False)
    )
    assert shell(ctx, "test ! -e pwned && stat -c %U src/pkg/app.py") == "sandbox\n"


@pytest.mark.docker
def test_write_file_handles_content_larger_than_one_chunk(ctx: ToolContext) -> None:
    content = "".join(f"line {i:06d}\n" for i in range(30000))  # 360 KB
    write(ctx, "big.txt", content)
    assert (
        shell(ctx, "sha256sum < big.txt").split()[0] == hashlib.sha256(content.encode()).hexdigest()
    )
    assert shell(ctx, "ls -A") == "big.txt\n"  # no temporary file left behind


@pytest.mark.docker
def test_write_file_keeps_permissions_of_existing_file(ctx: ToolContext) -> None:
    write(ctx, "run.sh", "echo one\n")
    shell(ctx, "chmod 755 run.sh")
    write(ctx, "run.sh", "echo two\n")
    assert shell(ctx, "./run.sh") == "two\n"


@pytest.mark.docker
def test_write_file_rejects_directory(ctx: ToolContext) -> None:
    shell(ctx, "mkdir src")
    output = call(ctx, "write_file", path="src", content="x")
    assert output == ToolOutput("src is a directory, not a file.", is_error=True)


@pytest.mark.docker
def test_read_file_line_range(ctx: ToolContext) -> None:
    write(ctx, "a.txt", "one\ntwo\nthree\nfour")
    assert call(ctx, "read_file", path="a.txt", start_line=2, end_line=3).text == "two\nthree\n"
    assert call(ctx, "read_file", path="a.txt", start_line=3, end_line=None).text == "three\nfour"
    assert call(ctx, "read_file", path="a.txt", start_line=None, end_line=1).text == "one\n"
    beyond = call(ctx, "read_file", path="a.txt", start_line=9, end_line=None)
    assert beyond == ToolOutput("a.txt has only 4 lines.", is_error=True)
    reversed_range = call(ctx, "read_file", path="a.txt", start_line=3, end_line=2)
    assert reversed_range.is_error


@pytest.mark.docker
def test_read_file_errors(ctx: ToolContext) -> None:
    shell(ctx, "mkdir d && printf 'a\\0b' > blob.bin && touch empty.txt")
    assert call(ctx, "read_file", path="nope.py", start_line=None, end_line=None) == ToolOutput(
        "nope.py does not exist.", is_error=True
    )
    assert call(ctx, "read_file", path="d", start_line=None, end_line=None).is_error
    binary = call(ctx, "read_file", path="blob.bin", start_line=None, end_line=None)
    assert binary.is_error and "binary" in binary.text
    empty = call(ctx, "read_file", path="empty.txt", start_line=None, end_line=None)
    assert empty == ToolOutput("empty.txt is empty.", is_error=False)


@pytest.mark.docker
def test_read_file_is_byte_capped(ctx: ToolContext) -> None:
    shell(ctx, "seq 1 20000 > numbers.txt")
    output = call(ctx, "read_file", path="numbers.txt", start_line=None, end_line=None)
    assert not output.is_error
    assert output.text.startswith("1\n2\n3\n")
    assert "bytes omitted" in output.text
    assert "20000\n" in output.text
    assert "numbers.txt has 20000 lines" in output.text


@pytest.mark.docker
def test_list_dir(ctx: ToolContext) -> None:
    shell(
        ctx,
        "mkdir -p src/pkg/deep/deeper node_modules/lib .git && touch src/pkg/a.py "
        "src/pkg/deep/deeper/hidden.py node_modules/lib/index.js README.md && "
        "ln -s README.md link",
    )
    output = call(ctx, "list_dir", path=".")
    assert output == ToolOutput(
        "./ (depth 3):\n"
        ".git/ (contents not listed)\n"
        "README.md\n"
        "link -> README.md\n"
        "node_modules/ (contents not listed)\n"
        "src/\n"
        "src/pkg/\n"
        "src/pkg/a.py\n"
        "src/pkg/deep/",
        is_error=False,
    )
    assert call(ctx, "list_dir", path="src/pkg/deep").text.endswith("deeper/\ndeeper/hidden.py")
    assert call(ctx, "list_dir", path="README.md") == ToolOutput(
        "README.md is not a directory.", is_error=True
    )
    shell(ctx, "mkdir empty")
    assert call(ctx, "list_dir", path="empty").text == "empty/ (depth 3):\n(empty directory)"


@pytest.mark.docker
def test_edit_file_replaces_exactly_one_match(ctx: ToolContext) -> None:
    write(ctx, "app.py", "def f():\n    return 1\n")
    output = call(ctx, "edit_file", path="app.py", old_text="return 1", new_text="return $HOME")
    assert output == ToolOutput("Edited app.py: replaced 1 occurrence.", is_error=False)
    assert shell(ctx, "cat app.py") == "def f():\n    return $HOME\n"


@pytest.mark.docker
def test_edit_file_reports_zero_matches(ctx: ToolContext) -> None:
    write(ctx, "app.py", "x = 1\n")
    output = call(ctx, "edit_file", path="app.py", old_text="y = 1", new_text="y = 2")
    assert output.is_error
    assert output.text.startswith("old_text matches 0 times in app.py.")


@pytest.mark.docker
def test_edit_file_reports_two_matches(ctx: ToolContext) -> None:
    write(ctx, "app.py", "x = 1\nx = 1\n")
    output = call(ctx, "edit_file", path="app.py", old_text="x = 1", new_text="x = 2")
    assert output.is_error
    assert output.text.startswith("old_text matches 2 times in app.py.")
    assert shell(ctx, "cat app.py") == "x = 1\nx = 1\n"


@pytest.mark.docker
def test_search(ctx: ToolContext) -> None:
    write(ctx, "src/a.py", "def alpha():\n    pass\n")
    write(ctx, "node_modules/x.js", "def alpha\n")
    assert call(ctx, "search", pattern=r"def \w+", path=None) == ToolOutput(
        "src/a.py:1:def alpha():", is_error=False
    )
    assert call(ctx, "search", pattern="alpha", path="src/a.py").text == "src/a.py:1:def alpha():"
    assert call(ctx, "search", pattern="beta", path="src") == ToolOutput(
        "No matches for 'beta' in src.", is_error=False
    )
    invalid = call(ctx, "search", pattern="(", path=None)
    assert invalid.is_error and invalid.text.startswith("search failed:")


@pytest.mark.docker
def test_run_command_returns_exit_code_stdout_and_stderr(ctx: ToolContext) -> None:
    output = call(ctx, "run_command", command="echo out; echo err >&2; exit 3", timeout_s=None)
    assert output == ToolOutput(
        "Exit code: 3\n--- stdout ---\nout\n\n--- stderr ---\nerr\n", is_error=False
    )


@pytest.mark.docker
def test_run_command_times_out(ctx: ToolContext) -> None:
    output = call(ctx, "run_command", command="echo started; sleep 30", timeout_s=1)
    assert output.is_error
    assert output.text.startswith("Timed out after 1 s and was killed")
    assert "started" in output.text


@pytest.mark.docker
def test_run_command_output_is_byte_capped(ctx: ToolContext) -> None:
    output = call(ctx, "run_command", command="seq 1 100000; seq 1 100000 >&2", timeout_s=None)
    assert output.text.count("bytes omitted") == 2
    assert "\n100000\n" in output.text


@pytest.mark.docker
def test_invalid_input_is_reported_to_the_agent(ctx: ToolContext) -> None:
    too_long = call(ctx, "run_command", command="true", timeout_s=601)
    assert too_long == ToolOutput(
        "Invalid input for run_command: timeout_s: timeout_s must be between 1 and 600",
        is_error=True,
    )
    extra = call(ctx, "list_dir", path=".", depth=5)
    assert extra.is_error and "depth" in extra.text
    missing = call(ctx, "read_file", path="a.txt")
    assert missing.is_error and "start_line" in missing.text


@pytest.mark.docker
@pytest.mark.parametrize("path", ["../etc/passwd", "/etc/passwd", "src/../../etc/passwd"])
def test_paths_outside_workspace_are_rejected(ctx: ToolContext, path: str) -> None:
    cases: list[tuple[str, dict[str, Any]]] = [
        ("read_file", {"path": path, "start_line": None, "end_line": None}),
        ("write_file", {"path": path, "content": "x"}),
        ("edit_file", {"path": path, "old_text": "root", "new_text": "x"}),
        ("list_dir", {"path": path}),
        ("search", {"pattern": "root", "path": path}),
    ]
    for name, tool_input in cases:
        output = call(ctx, name, **tool_input)
        assert output.is_error, name
        assert "outside /workspace" in output.text, name


@pytest.mark.docker
def test_symlinks_pointing_outside_are_rejected(ctx: ToolContext) -> None:
    shell(ctx, "ln -s /etc etc && ln -s /tmp/target.txt escape.txt")
    cases: list[tuple[str, dict[str, Any]]] = [
        ("read_file", {"path": "etc/passwd", "start_line": None, "end_line": None}),
        ("list_dir", {"path": "etc"}),
        ("search", {"pattern": "root", "path": "etc"}),
        ("write_file", {"path": "escape.txt", "content": "x"}),
        ("edit_file", {"path": "etc/passwd", "old_text": "root", "new_text": "x"}),
    ]
    for name, tool_input in cases:
        output = call(ctx, name, **tool_input)
        assert output.is_error, name
        assert "resolves outside /workspace through a symbolic link" in output.text, name
    assert shell(ctx, "test ! -e /tmp/target.txt && echo absent") == "absent\n"


@pytest.mark.docker
def test_absolute_path_inside_workspace_is_allowed(ctx: ToolContext) -> None:
    write(ctx, "/workspace/abs.txt", "ok\n")
    assert call(ctx, "read_file", path="abs.txt", start_line=None, end_line=None).text == "ok\n"


def test_unknown_tool_raises() -> None:
    ctx = ToolContext(sandbox=Sandbox.__new__(Sandbox), owned_files=None)
    with pytest.raises(ValueError, match="Unknown workspace tool"):
        asyncio.run(execute_tool("submit_spec", {}, ctx))
