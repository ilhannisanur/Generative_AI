"""Workspace tools: list_dir, read_file, write_file, edit_file, search and run_command.

Every tool runs inside the run's sandbox through `Sandbox.exec`. Paths are checked twice:
lexically here (no `..` or absolute path may leave /workspace) and physically in the
sandbox with `realpath`, so a symbolic link that points outside /workspace is rejected too.
File content never appears in a shell command as text: it travels base64-encoded and is
decoded by `base64 -d` inside the sandbox.

Every result the model sees is capped at OUTPUT_LIMIT_BYTES, keeping the head and the tail.
"""

from __future__ import annotations

import asyncio
import base64
import math
import posixpath
import shlex
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from anthropic import transform_schema
from anthropic.types.beta import BetaToolParam
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.llm.loop import ToolOutput
from app.sandbox.container import WORKSPACE, CommandResult, Sandbox

OUTPUT_LIMIT_BYTES = 16 * 1024
DEFAULT_COMMAND_TIMEOUT_S = 120
MAX_COMMAND_TIMEOUT_S = 600
FILE_OP_TIMEOUT_S = 30
LIST_DIR_DEPTH = 3
SKIPPED_DIRS = (".git", "node_modules", "__pycache__", ".venv")
MAX_EDIT_FILE_BYTES = 1024 * 1024
# Raw bytes written per sandbox exec. Base64 makes it 64 KiB, well under Linux's 128 KiB
# limit on a single command-line argument.
WRITE_CHUNK_BYTES = 48 * 1024
# Room left in a stream's share of the limit for truncation markers and notes.
_NOTE_ROOM_BYTES = 512

# Exit codes the path checks below use to report a problem to Python.
_EXIT_OUTSIDE = 90
_EXIT_MISSING = 91
_EXIT_IS_DIR = 92
_EXIT_NOT_DIR = 93
_EXIT_BINARY = 94
_EXIT_TOO_LARGE = 95
_EXIT_NOT_REGULAR = 96


@dataclass(frozen=True)
class ToolContext:
    sandbox: Sandbox
    owned_files: frozenset[str] | None  # None = no write restriction


class ToolError(Exception):
    """A problem the agent can fix; the message is returned to it as an error result."""


def cap_text(text: str, limit: int = OUTPUT_LIMIT_BYTES) -> str:
    """Keep the first and last `limit // 2` bytes of `text`, with a marker in between."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    half = limit // 2
    omitted = len(data) - 2 * half
    head = data[:half].decode("utf-8", errors="ignore")
    tail = data[-half:].decode("utf-8", errors="ignore")
    return f"{head}\n[... {omitted} bytes omitted ...]\n{tail}"


def workspace_path(path: str) -> str:
    """Normalize an agent-supplied path to an absolute path inside /workspace.

    Relative paths are taken from /workspace. Raises ToolError for paths that leave it.
    """
    if not path.strip():
        raise ToolError("The path is empty. Give a path relative to /workspace.")
    if "\x00" in path:
        raise ToolError("The path contains a NUL character.")
    resolved = posixpath.normpath(posixpath.join(WORKSPACE, path))
    if resolved != WORKSPACE and not resolved.startswith(WORKSPACE + "/"):
        raise ToolError(
            f"The path {path!r} is outside {WORKSPACE}. Use a path relative to {WORKSPACE}."
        )
    return resolved


def _display(path: str) -> str:
    return posixpath.relpath(path, WORKSPACE)


def _check_owned(ctx: ToolContext, path: str) -> None:
    """Rejects a write to `path` (normalized by `workspace_path`) outside the task's files.

    Owned files are normalized the same way, so `./a.py`, `a.py` and `/workspace/a.py`
    are one file. Only write_file and edit_file are checked here; writes made through
    run_command are caught after the task by comparing the changed paths.
    """
    if ctx.owned_files is None:
        return
    owned = {posixpath.normpath(posixpath.join(WORKSPACE, name)) for name in ctx.owned_files}
    if path in owned:
        return
    if owned:
        allowed = "Your task may only change these files: " + ", ".join(
            sorted(_display(name) for name in owned)
        )
    else:
        allowed = "Your task owns no files"
    raise ToolError(
        f"{_display(path)} is not one of your task's files. {allowed}. If other files need "
        "changes, do not make them: describe them in the notes of your task result instead."
    )


def _path_script(path: str, body: str) -> str:
    """Shell script that resolves `path` physically into $p, rejects escapes, then runs body."""
    return (
        f"p=$(realpath -m -- {shlex.quote(path)})\n"
        f'case "$p" in {WORKSPACE}|{WORKSPACE}/*) ;; *) exit {_EXIT_OUTSIDE} ;; esac\n'
        f"{body}"
    )


async def _exec(ctx: ToolContext, script: str, timeout_s: int, max_bytes: int) -> CommandResult:
    return await asyncio.to_thread(ctx.sandbox.exec, script, timeout_s, max_bytes)


def _first_lines(text: str, limit: int = 500) -> str:
    return cap_text(text.strip(), limit) or "no error message"


def _check_path_result(result: CommandResult, path: str, action: str) -> None:
    """Turn a failed path-script result into a ToolError the agent can act on."""
    if result.exit_code == 0:
        return
    name = _display(path)
    messages = {
        _EXIT_OUTSIDE: (
            f"{name} resolves outside {WORKSPACE} through a symbolic link. "
            f"Only paths inside {WORKSPACE} are allowed."
        ),
        _EXIT_MISSING: f"{name} does not exist.",
        _EXIT_IS_DIR: f"{name} is a directory, not a file.",
        _EXIT_NOT_DIR: f"{name} is not a directory.",
        _EXIT_BINARY: f"{name} is a binary file. Inspect it with run_command instead.",
        _EXIT_TOO_LARGE: (
            f"{name} is larger than {MAX_EDIT_FILE_BYTES} bytes, too large for edit_file. "
            "Change it with run_command or rewrite it with write_file."
        ),
        _EXIT_NOT_REGULAR: f"{name} is not a regular file.",
    }
    if result.exit_code in messages:
        raise ToolError(messages[result.exit_code])
    if result.timed_out:
        raise ToolError(f"{action} {name} timed out after {FILE_OP_TIMEOUT_S} s.")
    raise ToolError(f"Could not {action} {name}: {_first_lines(result.stderr)}")


# --- inputs ----------------------------------------------------------------------------


class ToolInput(BaseModel):
    """Strict tool inputs: no extra fields, every field required, null where optional."""

    model_config = ConfigDict(extra="forbid")


class ListDirInput(ToolInput):
    path: str = Field(description="Directory relative to /workspace; use '.' for the root")


class ReadFileInput(ToolInput):
    path: str = Field(description="File relative to /workspace")
    start_line: int | None = Field(description="First line to return, 1-based; null for 1")
    end_line: int | None = Field(
        description="Last line to return, inclusive; null for the end of the file"
    )

    @field_validator("start_line", "end_line")
    @classmethod
    def _positive(cls, value: int | None) -> int | None:
        if value is not None and value < 1:
            raise ValueError("line numbers start at 1")
        return value


class WriteFileInput(ToolInput):
    path: str = Field(description="File relative to /workspace; parent directories are created")
    content: str = Field(description="The complete new content of the file")


class EditFileInput(ToolInput):
    path: str = Field(description="File relative to /workspace")
    old_text: str = Field(
        description="Exact text to replace, including whitespace; must occur exactly once"
    )
    new_text: str = Field(description="Text that replaces old_text")


class SearchInput(ToolInput):
    pattern: str = Field(description="Regular expression (ripgrep syntax)")
    path: str | None = Field(
        description="File or directory relative to /workspace to search; null for the root"
    )


class RunCommandInput(ToolInput):
    command: str = Field(description="Bash command, run from /workspace")
    timeout_s: int | None = Field(
        description=(
            f"Seconds before the command is killed; null for {DEFAULT_COMMAND_TIMEOUT_S}, "
            f"at most {MAX_COMMAND_TIMEOUT_S}"
        )
    )

    @field_validator("timeout_s")
    @classmethod
    def _timeout_in_range(cls, value: int | None) -> int | None:
        if value is not None and not 1 <= value <= MAX_COMMAND_TIMEOUT_S:
            raise ValueError(f"timeout_s must be between 1 and {MAX_COMMAND_TIMEOUT_S}")
        return value


# --- tools -----------------------------------------------------------------------------


async def _list_dir(args: ListDirInput, ctx: ToolContext) -> ToolOutput:
    path = workspace_path(args.path)
    pruned = " -o ".join(f"-name {shlex.quote(name)}" for name in SKIPPED_DIRS)
    body = (
        f'[ -e "$p" ] || exit {_EXIT_MISSING}\n'
        f'[ -d "$p" ] || exit {_EXIT_NOT_DIR}\n'
        f'cd -- "$p" || exit 1\n'
        f"find . -mindepth 1 -maxdepth {LIST_DIR_DEPTH} "
        f"\\( -type d \\( {pruned} \\) -printf '%P/ (contents not listed)\\n' -prune \\) "
        "-o \\( -type d -printf '%P/\\n' \\) "
        "-o \\( -type l -printf '%P -> %l\\n' \\) "
        "-o -printf '%P\\n' | LC_ALL=C sort\n"
    )
    result = await _exec(
        ctx,
        _path_script(path, body),
        FILE_OP_TIMEOUT_S,
        2 * (OUTPUT_LIMIT_BYTES - _NOTE_ROOM_BYTES),
    )
    _check_path_result(result, path, "list")
    listing = result.stdout.rstrip("\n")
    header = f"{_display(path)}/ (depth {LIST_DIR_DEPTH}):"
    if not listing:
        return ToolOutput(f"{header}\n(empty directory)", is_error=False)
    note = "\n[Listing truncated. List a subdirectory to see more.]" if result.truncated else ""
    return ToolOutput(cap_text(f"{header}\n{listing}{note}"), is_error=False)


async def _read_file(args: ReadFileInput, ctx: ToolContext) -> ToolOutput:
    path = workspace_path(args.path)
    start, end = args.start_line, args.end_line
    if start is not None and end is not None and end < start:
        raise ToolError("end_line must not be smaller than start_line.")
    if start is None and end is None:
        printer = 'cat -- "$p"'
    else:
        printer = f"sed -n '{start or 1},{end if end is not None else '$'}p' -- \"$p\""
    body = (
        f'[ -e "$p" ] || exit {_EXIT_MISSING}\n'
        f'[ -d "$p" ] && exit {_EXIT_IS_DIR}\n'
        f'[ -f "$p" ] || exit {_EXIT_NOT_REGULAR}\n'
        f'if [ -s "$p" ] && ! grep -qI \'\' -- "$p"; then exit {_EXIT_BINARY}; fi\n'
        "grep -c '' -- \"$p\"\n"
        f"{printer}\n"
    )
    result = await _exec(
        ctx,
        _path_script(path, body),
        FILE_OP_TIMEOUT_S,
        2 * (OUTPUT_LIMIT_BYTES - _NOTE_ROOM_BYTES),
    )
    _check_path_result(result, path, "read")
    count_line, _, content = result.stdout.partition("\n")
    total = int(count_line)
    name = _display(path)
    if total == 0:
        return ToolOutput(f"{name} is empty.", is_error=False)
    if start is not None and start > total:
        raise ToolError(f"{name} has only {total} lines.")
    if result.truncated:
        content += (
            f"\n[Output truncated: {name} has {total} lines. "
            "Read a smaller range with start_line and end_line.]"
        )
    return ToolOutput(cap_text(content), is_error=False)


async def _write_bytes(ctx: ToolContext, path: str, data: bytes) -> None:
    """Write `data` to `path` atomically: chunks go to a temporary file that is then renamed.

    Missing parent directories are created. An existing file keeps its permissions.
    """
    temp_name = f".devteam-write-{uuid.uuid4().hex}"
    chunks = [data[i : i + WRITE_CHUNK_BYTES] for i in range(0, len(data), WRITE_CHUNK_BYTES)]
    if not chunks:
        chunks = [b""]
    for index, chunk in enumerate(chunks):
        encoded = base64.b64encode(chunk).decode("ascii")
        redirect = ">" if index == 0 else ">>"
        body = f'[ -d "$p" ] && exit {_EXIT_IS_DIR}\nd=$(dirname -- "$p")\n'
        if index == 0:
            body += 'mkdir -p -- "$d" || exit 1\n'
        body += (
            f'tmp="$d/{temp_name}"\n'
            f"printf %s '{encoded}' | base64 -d {redirect} \"$tmp\" "
            '|| { rm -f -- "$tmp"; exit 1; }\n'
        )
        if index == len(chunks) - 1:
            body += (
                '[ -f "$p" ] && chmod --reference="$p" -- "$tmp"\n'
                'mv -f -- "$tmp" "$p" || { rm -f -- "$tmp"; exit 1; }\n'
            )
        result = await _exec(ctx, _path_script(path, body), FILE_OP_TIMEOUT_S, 4096)
        _check_path_result(result, path, "write")


async def _write_file(args: WriteFileInput, ctx: ToolContext) -> ToolOutput:
    path = workspace_path(args.path)
    _check_owned(ctx, path)
    data = args.content.encode("utf-8")
    await _write_bytes(ctx, path, data)
    return ToolOutput(f"Wrote {len(data)} bytes to {_display(path)}.", is_error=False)


def count_occurrences(text: str, needle: str) -> int:
    """Count matches of `needle` in `text`, overlapping ones included."""
    count, index = 0, text.find(needle)
    while index != -1:
        count += 1
        index = text.find(needle, index + 1)
    return count


async def _edit_file(args: EditFileInput, ctx: ToolContext) -> ToolOutput:
    path = workspace_path(args.path)
    _check_owned(ctx, path)
    name = _display(path)
    if not args.old_text:
        raise ToolError("old_text is empty. Give the exact text to replace.")
    if args.old_text == args.new_text:
        raise ToolError("old_text and new_text are identical, so there is nothing to change.")
    body = (
        f'[ -e "$p" ] || exit {_EXIT_MISSING}\n'
        f'[ -d "$p" ] && exit {_EXIT_IS_DIR}\n'
        f'[ -f "$p" ] || exit {_EXIT_NOT_REGULAR}\n'
        f'[ "$(stat -c %s -- "$p")" -le {MAX_EDIT_FILE_BYTES} ] || exit {_EXIT_TOO_LARGE}\n'
        'base64 -w0 -- "$p"\n'
    )
    encoded_limit = 4 * math.ceil(MAX_EDIT_FILE_BYTES / 3)
    result = await _exec(
        ctx, _path_script(path, body), FILE_OP_TIMEOUT_S, 2 * (encoded_limit + 1024)
    )
    _check_path_result(result, path, "read")
    if result.truncated:
        raise RuntimeError(f"Reading {path} for edit_file returned truncated output")
    try:
        text = base64.b64decode(result.stdout).decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"{name} is not UTF-8 text, so edit_file cannot change it.") from None
    matches = count_occurrences(text, args.old_text)
    if matches == 0:
        raise ToolError(
            f"old_text matches 0 times in {name}. Read the file and copy the text exactly, "
            "including whitespace and indentation."
        )
    if matches > 1:
        raise ToolError(
            f"old_text matches {matches} times in {name}. Include more surrounding lines so "
            "it matches exactly once."
        )
    await _write_bytes(ctx, path, text.replace(args.old_text, args.new_text, 1).encode("utf-8"))
    return ToolOutput(f"Edited {name}: replaced 1 occurrence.", is_error=False)


async def _search(args: SearchInput, ctx: ToolContext) -> ToolOutput:
    path = workspace_path(args.path if args.path is not None else ".")
    if not args.pattern:
        raise ToolError("The pattern is empty.")
    globs = " ".join(f"--glob={shlex.quote('!' + name)}" for name in SKIPPED_DIRS)
    body = (
        f'[ -e "$p" ] || exit {_EXIT_MISSING}\n'
        # Without a path argument rg searches the working directory and prints paths
        # without a "./" prefix; stdin is /dev/null so rg does not search it instead.
        f'if [ "$p" = {WORKSPACE} ]; then set --; else set -- "${{p#{WORKSPACE}/}}"; fi\n'
        f"cd {WORKSPACE} || exit 1\n"
        "rg --with-filename --line-number --no-heading --color=never "
        f"--max-columns=300 --max-columns-preview {globs} "
        f'-e {shlex.quote(args.pattern)} -- "$@" < /dev/null\n'
    )
    result = await _exec(
        ctx,
        _path_script(path, body),
        FILE_OP_TIMEOUT_S,
        2 * (OUTPUT_LIMIT_BYTES - _NOTE_ROOM_BYTES),
    )
    if result.exit_code == 1:
        return ToolOutput(f"No matches for {args.pattern!r} in {_display(path)}.", is_error=False)
    if result.exit_code == 2:
        if not result.stdout:
            raise ToolError(f"search failed: {_first_lines(result.stderr)}")
    else:
        _check_path_result(result, path, "search")
    note = "\n[Results truncated. Narrow the pattern or the path.]" if result.truncated else ""
    return ToolOutput(cap_text(result.stdout.rstrip("\n") + note), is_error=False)


async def _run_command(args: RunCommandInput, ctx: ToolContext) -> ToolOutput:
    if not args.command.strip():
        raise ToolError("The command is empty.")
    timeout_s = args.timeout_s if args.timeout_s is not None else DEFAULT_COMMAND_TIMEOUT_S
    # stdout and stderr each get half of what is left after the headers.
    result = await _exec(ctx, args.command, timeout_s, OUTPUT_LIMIT_BYTES - 2 * _NOTE_ROOM_BYTES)
    if result.timed_out:
        status = f"Timed out after {timeout_s} s and was killed (exit code {result.exit_code})."
    else:
        status = f"Exit code: {result.exit_code}"
    text = (
        f"{status}\n--- stdout ---\n{result.stdout or '(empty)'}\n"
        f"--- stderr ---\n{result.stderr or '(empty)'}"
    )
    return ToolOutput(cap_text(text), is_error=result.timed_out)


# --- registry --------------------------------------------------------------------------


@dataclass(frozen=True)
class _Tool:
    description: str
    input_model: type[ToolInput]
    run: Callable[[Any, ToolContext], Awaitable[ToolOutput]]


_TOOLS: dict[str, _Tool] = {
    "list_dir": _Tool(
        f"List a directory in /workspace, {LIST_DIR_DEPTH} levels deep. Directories end in "
        f"'/'. The contents of {', '.join(SKIPPED_DIRS)} are not listed.",
        ListDirInput,
        _list_dir,
    ),
    "read_file": _Tool(
        "Read a text file in /workspace, optionally only a range of lines. Long output is "
        f"cut to {OUTPUT_LIMIT_BYTES // 1024} KiB, keeping the start and the end.",
        ReadFileInput,
        _read_file,
    ),
    "write_file": _Tool(
        "Create a file in /workspace or replace its whole content. Missing parent "
        "directories are created.",
        WriteFileInput,
        _write_file,
    ),
    "edit_file": _Tool(
        "Replace one exact occurrence of old_text with new_text in a file in /workspace. "
        "Fails when old_text occurs zero times or more than once.",
        EditFileInput,
        _edit_file,
    ),
    "search": _Tool(
        "Search file contents in /workspace with a ripgrep regular expression. Returns "
        "matching lines as path:line:text.",
        SearchInput,
        _search,
    ),
    "run_command": _Tool(
        "Run a bash command in /workspace inside the sandbox and return its exit code, "
        f"stdout and stderr. Each output is cut to about {OUTPUT_LIMIT_BYTES // 2048} KiB, "
        "keeping the start and the end.",
        RunCommandInput,
        _run_command,
    ),
}


def tool_definitions(names: Sequence[str]) -> list[BetaToolParam]:
    """Claude tool definitions (name, description, input_schema) for the named tools.

    The output is byte-stable across calls so it can be prompt-cached. The agent loop adds
    `strict` and `eager_input_streaming`.
    """
    unknown = [name for name in names if name not in _TOOLS]
    if unknown:
        raise ValueError(f"Unknown workspace tools: {', '.join(unknown)}")
    return [
        {
            "name": name,
            "description": _TOOLS[name].description,
            "input_schema": transform_schema(_TOOLS[name].input_model),
        }
        for name in names
    ]


def _validation_message(name: str, error: ValidationError) -> str:
    problems = []
    for item in error.errors():
        field = ".".join(str(part) for part in item["loc"]) or "input"
        message = item["msg"].removeprefix("Value error, ")
        problems.append(f"{field}: {message}")
    return f"Invalid input for {name}: " + "; ".join(problems)


async def execute_tool(name: str, tool_input: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    """Validate `tool_input` and run the workspace tool `name` in the sandbox.

    Problems the agent can fix come back as an error ToolOutput. An unknown tool name or a
    failure of the sandbox itself raises.
    """
    tool = _TOOLS.get(name)
    if tool is None:
        raise ValueError(f"Unknown workspace tool: {name}")
    try:
        args = tool.input_model.model_validate(tool_input)
    except ValidationError as error:
        return ToolOutput(cap_text(_validation_message(name, error)), is_error=True)
    try:
        return await tool.run(args, ctx)
    except ToolError as error:
        return ToolOutput(cap_text(str(error)), is_error=True)
