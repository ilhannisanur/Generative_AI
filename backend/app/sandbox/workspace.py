"""Git inside a run's workspace, and read access to the workspace for the API.

Every agent step becomes one commit, so the Reviewer and the UI can see what each step
changed. Commits are made inside the run's sandbox with the git identity set in the
sandbox image.

The functions that take a `run_id` also work after the run's container was removed: they
then start a short-lived reader container on the run's volume (read-only, no network)
and remove it afterwards.

Paths are checked as the agent tools check them: lexically with `workspace_path`, then
physically with `realpath` in the container, so a symbolic link cannot lead outside
/workspace. Every output is byte-capped.

All functions are blocking; async callers wrap them in `asyncio.to_thread`.
"""

from __future__ import annotations

import base64
import posixpath
import re
import shlex
from collections.abc import Iterator
from contextlib import contextmanager

import docker
from docker import DockerClient

from app.config import get_settings
from app.sandbox.container import (
    SANDBOX_USER,
    WORKSPACE,
    CommandResult,
    Sandbox,
    container_name,
    volume_name,
)
from app.schemas.run import FileContent, FileEntry, StepDiff
from app.tools.workspace import SKIPPED_DIRS, ToolError, workspace_path

GIT_TIMEOUT_S = 60
INITIAL_COMMIT_MESSAGE = "Start of the run"
# Enough for any list of changed paths; a longer one fails loudly instead of being cut.
CHANGED_PATHS_LIMIT_BYTES = 1024 * 1024
MAX_TREE_ENTRIES = 5000
TREE_LIMIT_BYTES = 2 * 1024 * 1024
BINARY_SNIFF_BYTES = 8192

GITIGNORE = """\
__pycache__/
*.py[cod]
.pytest_cache/
.mypy_cache/
.ruff_cache/
.venv/
venv/
*.egg-info/
build/
dist/
.coverage
htmlcov/
node_modules/
"""

_COMMIT_ID = re.compile(r"[0-9a-f]{4,40}")

# Exit codes the scripts below use to report a problem to Python.
_EXIT_NOTHING_TO_COMMIT = 80
_EXIT_ALREADY_INITIALIZED = 81
_EXIT_UNKNOWN_COMMIT = 82
_EXIT_OUTSIDE = 90
_EXIT_MISSING = 91
_EXIT_IS_DIR = 92
_EXIT_BINARY = 94
_EXIT_NOT_REGULAR = 96


class WorkspaceNotFoundError(LookupError):
    """The run's workspace, a file in it, or a commit does not exist. The message is readable."""


class WorkspaceRequestError(ValueError):
    """The request cannot be served, for example a path outside the workspace or a binary
    file. The message is readable."""


def _run(sandbox: Sandbox, script: str, max_bytes: int) -> CommandResult:
    return sandbox.exec("set -u\n" + script, GIT_TIMEOUT_S, max_bytes)


def _fail(result: CommandResult, action: str) -> RuntimeError:
    detail = (result.stderr.strip() or result.stdout.strip())[:500] or "no error message"
    if result.timed_out:
        return RuntimeError(f"Could not {action}: timed out after {GIT_TIMEOUT_S} s")
    return RuntimeError(f"Could not {action} (exit code {result.exit_code}): {detail}")


def _commit_id(commit: str) -> str:
    if not _COMMIT_ID.fullmatch(commit):
        raise WorkspaceNotFoundError(f"There is no step {commit!r} in this run.")
    return commit


# --- inside the run's sandbox ------------------------------------------------------------


def init_repo(sandbox: Sandbox) -> str:
    """Creates the workspace repository with a `.gitignore` and returns the initial commit."""
    script = (
        f"[ -e .git ] && exit {_EXIT_ALREADY_INITIALIZED}\n"
        "git init -q -b main\n"
        f"printf %s {shlex.quote(GITIGNORE)} > .gitignore\n"
        "git add -A\n"
        f"git commit -q -m {shlex.quote(INITIAL_COMMIT_MESSAGE)}\n"
        "git rev-parse HEAD\n"
    )
    result = _run(sandbox, script, 8192)
    if result.exit_code == _EXIT_ALREADY_INITIALIZED:
        raise RuntimeError("The workspace already has a git repository")
    if result.exit_code != 0:
        raise _fail(result, "initialize the workspace repository")
    return result.stdout.strip()


def commit_step(sandbox: Sandbox, message: str) -> str | None:
    """Commits every change in the workspace and returns the commit; None if nothing changed.

    Not safe to run concurrently on the same workspace: git's index lock makes a second
    commit fail. The scheduler serializes commits.
    """
    if not message.strip():
        raise ValueError("A commit message is required")
    encoded = base64.b64encode(message.encode("utf-8")).decode("ascii")
    script = (
        "git add -A\n"
        f"git diff --cached --quiet && exit {_EXIT_NOTHING_TO_COMMIT}\n"
        f"printf %s '{encoded}' | base64 -d | git commit -q -F -\n"
        "git rev-parse HEAD\n"
    )
    result = _run(sandbox, script, 8192)
    if result.exit_code == _EXIT_NOTHING_TO_COMMIT:
        return None
    if result.exit_code != 0:
        raise _fail(result, "commit the step")
    return result.stdout.strip()


def diff_since(sandbox: Sandbox, base_commit: str, max_bytes: int) -> str:
    """The committed changes from `base_commit` to the latest commit, for the Reviewer.

    A diff longer than `max_bytes` keeps its beginning and end with a marker in between.
    """
    commit = _commit_id(base_commit)
    script = (
        f"git cat-file -e {commit}^{{commit}} 2>/dev/null || exit {_EXIT_UNKNOWN_COMMIT}\n"
        f"git diff --no-color --no-ext-diff {commit} HEAD\n"
    )
    result = _run(sandbox, script, 2 * max_bytes)
    if result.exit_code == _EXIT_UNKNOWN_COMMIT:
        raise WorkspaceNotFoundError(f"There is no step {base_commit!r} in this run.")
    if result.exit_code != 0:
        raise _fail(result, "diff the workspace")
    return result.stdout


def changed_paths(sandbox: Sandbox) -> list[str]:
    """Workspace-relative paths changed, added or deleted since the last commit.

    Ignored files (see GITIGNORE) are not included.
    """
    script = (
        "git diff --name-only --no-renames -z HEAD\ngit ls-files --others --exclude-standard -z\n"
    )
    result = _run(sandbox, script, 2 * CHANGED_PATHS_LIMIT_BYTES)
    if result.exit_code != 0:
        raise _fail(result, "list the changed files")
    if result.truncated:
        raise RuntimeError(
            f"The list of changed files is longer than {CHANGED_PATHS_LIMIT_BYTES} bytes"
        )
    return sorted({path for path in result.stdout.split("\0") if path})


# --- by run ID, with or without the run's container --------------------------------------


@contextmanager
def _workspace_reader(client: DockerClient, run_id: str) -> Iterator[Sandbox]:
    """The run's own container while it runs, otherwise a temporary read-only one."""
    try:
        container = client.containers.get(container_name(run_id))
    except docker.errors.NotFound:
        container = None
    if container is not None and container.status == "running":
        yield Sandbox(client, container)
        return

    try:
        client.volumes.get(volume_name(run_id))
    except docker.errors.NotFound:
        raise WorkspaceNotFoundError("This run has no workspace.") from None
    settings = get_settings()
    reader = client.containers.run(
        settings.sandbox_image,
        detach=True,
        init=True,
        user=SANDBOX_USER,
        working_dir=WORKSPACE,
        volumes={volume_name(run_id): {"bind": WORKSPACE, "mode": "ro"}},
        read_only=True,
        tmpfs={"/tmp": "rw,size=16m"},  # noqa: S108  (container path, not the host's)
        network_mode="none",
        mem_limit="256m",
        pids_limit=64,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges"],
        labels={"devteam.run_id": run_id, "devteam.reader": "true"},
    )
    try:
        yield Sandbox(client, reader)
    finally:
        reader.remove(force=True)


def step_diff(client: DockerClient, run_id: str, commit: str, max_bytes: int) -> StepDiff:
    """What one step (commit) changed, with its message."""
    commit_id = _commit_id(commit)
    check = f"git cat-file -e {commit_id}^{{commit}} 2>/dev/null || exit {_EXIT_UNKNOWN_COMMIT}\n"
    with _workspace_reader(client, run_id) as sandbox:
        header = _run(sandbox, check + f"git log -1 --format='%H%n%B' {commit_id}\n", 65536)
        if header.exit_code == _EXIT_UNKNOWN_COMMIT:
            raise WorkspaceNotFoundError(f"There is no step {commit!r} in this run.")
        if header.exit_code != 0:
            raise _fail(header, "read the step")
        diff = _run(
            sandbox,
            f"git show --no-color --no-ext-diff --format= {commit_id}\n",
            2 * max_bytes,
        )
        if diff.exit_code != 0:
            raise _fail(diff, "diff the step")
    full_id, _, message = header.stdout.partition("\n")
    return StepDiff(
        commit=full_id,
        message=message.strip(),
        diff=diff.stdout,
        truncated=diff.truncated,
    )


def list_tree(client: DockerClient, run_id: str) -> list[FileEntry]:
    """Every directory and regular file in the workspace, sorted by path.

    Skips SKIPPED_DIRS (such as .git and node_modules) and symbolic links.
    """
    pruned = " -o ".join(f"-name {shlex.quote(name)}" for name in SKIPPED_DIRS)
    script = (
        f"find . -mindepth 1 \\( -type d \\( {pruned} \\) -prune \\) "
        "-o \\( -type d -printf 'd\\t\\t%P\\0' \\) "
        "-o \\( -type f -printf 'f\\t%s\\t%P\\0' \\) "
        f"| head -z -n {MAX_TREE_ENTRIES + 1}\n"
    )
    with _workspace_reader(client, run_id) as sandbox:
        result = _run(sandbox, script, 2 * TREE_LIMIT_BYTES)
    if result.exit_code != 0:
        raise _fail(result, "list the workspace")
    records = [record for record in result.stdout.split("\0") if record]
    if result.truncated or len(records) > MAX_TREE_ENTRIES:
        raise WorkspaceRequestError(
            f"The workspace has more than {MAX_TREE_ENTRIES} files and folders to show."
        )
    entries = []
    for record in records:
        kind, size, path = record.split("\t", 2)
        if kind == "d":
            entries.append(FileEntry(path=path, type="dir", size=None))
        else:
            entries.append(FileEntry(path=path, type="file", size=int(size)))
    return sorted(entries, key=lambda entry: entry.path)


def read_workspace_file(
    client: DockerClient, run_id: str, path: str, max_bytes: int
) -> FileContent:
    """The first `max_bytes` bytes of a text file in the workspace."""
    try:
        absolute = workspace_path(path)
    except ToolError as error:
        raise WorkspaceRequestError(str(error)) from None
    relative = posixpath.relpath(absolute, WORKSPACE)
    script = (
        f"p=$(realpath -m -- {shlex.quote(absolute)})\n"
        f'case "$p" in {WORKSPACE}|{WORKSPACE}/*) ;; *) exit {_EXIT_OUTSIDE} ;; esac\n'
        f'[ -e "$p" ] || exit {_EXIT_MISSING}\n'
        f'[ -d "$p" ] && exit {_EXIT_IS_DIR}\n'
        f'[ -f "$p" ] || exit {_EXIT_NOT_REGULAR}\n'
        f'if [ -s "$p" ] && ! head -c {BINARY_SNIFF_BYTES} -- "$p" | grep -qI \'\'; '
        f"then exit {_EXIT_BINARY}; fi\n"
        'stat -c %s -- "$p"\n'
        f'head -c {max_bytes} -- "$p"\n'
    )
    with _workspace_reader(client, run_id) as sandbox:
        # Room for the size line, so the content itself is never cut by the exec cap.
        result = _run(sandbox, script, 2 * (max_bytes + 64))
    problems = {
        _EXIT_OUTSIDE: WorkspaceRequestError(
            f"{relative} points outside the workspace, so it cannot be shown."
        ),
        _EXIT_MISSING: WorkspaceNotFoundError(f"{relative} does not exist."),
        _EXIT_IS_DIR: WorkspaceRequestError(f"{relative} is a folder, not a file."),
        _EXIT_NOT_REGULAR: WorkspaceRequestError(f"{relative} is not a regular file."),
        _EXIT_BINARY: WorkspaceRequestError(f"{relative} is a binary file and cannot be shown."),
    }
    if result.exit_code in problems:
        raise problems[result.exit_code]
    if result.exit_code != 0:
        raise _fail(result, f"read {relative}")
    size_line, _, content = result.stdout.partition("\n")
    return FileContent(path=relative, content=content, truncated=int(size_line) > max_bytes)
