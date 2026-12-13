import contextlib
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import docker
import pytest

from app.config import get_settings
from app.sandbox.container import Sandbox, volume_name
from app.sandbox.workspace import (
    INITIAL_COMMIT_MESSAGE,
    WorkspaceNotFoundError,
    WorkspaceRequestError,
    changed_paths,
    commit_step,
    diff_since,
    init_repo,
    list_tree,
    read_workspace_file,
    step_diff,
)
from app.schemas.run import FileEntry

pytestmark = pytest.mark.docker


@dataclass
class Workspace:
    client: docker.DockerClient
    run_id: str
    sandbox: Sandbox

    def sh(self, command: str) -> None:
        result = self.sandbox.exec(command, timeout_s=30, max_output_bytes=8192)
        assert result.exit_code == 0, result.stderr

    def readers(self) -> list[str | None]:
        containers = self.client.containers.list(
            all=True, filters={"label": f"devteam.run_id={self.run_id}"}
        )
        return [c.name for c in containers if c.labels.get("devteam.reader") == "true"]


@pytest.fixture
def ws() -> Iterator[Workspace]:
    client = docker.from_env()
    run_id = f"test-{uuid.uuid4().hex[:12]}"
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        yield Workspace(client, run_id, box)
    finally:
        with contextlib.suppress(docker.errors.NotFound):  # a test may remove it itself
            box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


def test_init_repo_commits_gitignore(ws: Workspace) -> None:
    initial = init_repo(ws.sandbox)

    assert len(initial) == 40
    diff = step_diff(ws.client, ws.run_id, initial, 65536)
    assert diff.commit == initial
    assert diff.message == INITIAL_COMMIT_MESSAGE
    assert "+__pycache__/" in diff.diff
    assert "+node_modules/" in diff.diff
    with pytest.raises(RuntimeError, match="already has a git repository"):
        init_repo(ws.sandbox)


def test_commit_step_with_and_without_changes(ws: Workspace) -> None:
    initial = init_repo(ws.sandbox)
    assert commit_step(ws.sandbox, "Nothing yet") is None

    ws.sh("mkdir -p app && printf 'def add(a, b):\\n    return a + b\\n' > app/calc.py")
    first = commit_step(ws.sandbox, "Engineer 1: T1 add calc")
    assert first is not None and first != initial
    assert commit_step(ws.sandbox, "Engineer 1: nothing new") is None

    # The message is passed as data, never as shell text.
    ws.sh("echo 'x = 1' > app/other.py")
    tricky = "Fix: handle `$(rm -rf /)` and 'quotes'\n\nSecond paragraph"
    second = commit_step(ws.sandbox, tricky)
    assert second is not None
    assert step_diff(ws.client, ws.run_id, second, 65536).message == tricky


def test_commit_and_diff_identity(ws: Workspace) -> None:
    init_repo(ws.sandbox)
    result = ws.sandbox.exec("git log -1 --format='%an <%ae>'", 30, 4096)
    assert result.stdout.strip() == "DevTeam Agent <agent@devteam.local>"


def test_changed_paths_lists_uncommitted_changes_but_not_ignored_files(ws: Workspace) -> None:
    init_repo(ws.sandbox)
    ws.sh("echo a > keep.py && echo b > gone.py && echo c > old.py")
    commit_step(ws.sandbox, "Add files")

    ws.sh(
        "echo changed > keep.py && rm gone.py && mv old.py renamed.py"
        " && mkdir -p pkg/__pycache__ && echo x > pkg/__pycache__/m.pyc && echo n > pkg/new.py"
    )

    assert changed_paths(ws.sandbox) == ["gone.py", "keep.py", "old.py", "pkg/new.py", "renamed.py"]
    commit_step(ws.sandbox, "Change files")
    assert changed_paths(ws.sandbox) == []


def test_diff_since_covers_every_step_after_the_base(ws: Workspace) -> None:
    initial = init_repo(ws.sandbox)
    ws.sh("echo 'first' > a.txt")
    commit_step(ws.sandbox, "Step 1")
    ws.sh("echo 'second' > b.txt")
    commit_step(ws.sandbox, "Step 2")

    diff = diff_since(ws.sandbox, initial, 65536)
    assert "+first" in diff and "+second" in diff

    ws.sh("head -c 50000 /dev/zero | tr '\\0' 'x' | fold -w 100 > big.txt")
    commit_step(ws.sandbox, "Big file")
    capped = diff_since(ws.sandbox, initial, 4000)
    assert "bytes omitted" in capped
    assert len(capped.encode()) < 4500

    with pytest.raises(WorkspaceNotFoundError):
        diff_since(ws.sandbox, "deadbeef", 4000)
    with pytest.raises(WorkspaceNotFoundError):
        diff_since(ws.sandbox, "HEAD; rm -rf .", 4000)


def test_step_diff_shows_one_step_only(ws: Workspace) -> None:
    init_repo(ws.sandbox)
    ws.sh("echo 'one' > a.txt")
    commit_step(ws.sandbox, "Step 1")
    ws.sh("echo 'two' >> a.txt")
    second = commit_step(ws.sandbox, "Step 2")
    assert second is not None

    diff = step_diff(ws.client, ws.run_id, second[:12], 65536)

    assert diff.commit == second
    assert diff.message == "Step 2"
    assert "+two" in diff.diff
    assert "+one" not in diff.diff
    assert not diff.truncated
    with pytest.raises(WorkspaceNotFoundError):
        step_diff(ws.client, ws.run_id, "0" * 40, 65536)


def test_reads_work_while_running_and_after_the_container_is_removed(ws: Workspace) -> None:
    init_repo(ws.sandbox)
    ws.sh(
        "mkdir -p src/pkg node_modules/dep && printf 'hello\\n' > src/pkg/main.py"
        " && echo 'module.exports = 1' > node_modules/dep/index.js"
        " && mkdir -p .pytest_cache/v/cache && echo '[]' > .pytest_cache/v/cache/nodeids"
        " && ln -s src/pkg/main.py link.py"
    )
    step = commit_step(ws.sandbox, "Add main")
    assert step is not None
    expected_tree = [
        FileEntry(path=".gitignore", type="file", size=len(_gitignore(ws))),
        FileEntry(path="src", type="dir", size=None),
        FileEntry(path="src/pkg", type="dir", size=None),
        FileEntry(path="src/pkg/main.py", type="file", size=6),
    ]

    assert list_tree(ws.client, ws.run_id) == expected_tree
    assert read_workspace_file(ws.client, ws.run_id, "src/pkg/main.py", 1000).content == "hello\n"

    ws.sandbox.remove()

    assert list_tree(ws.client, ws.run_id) == expected_tree
    content = read_workspace_file(ws.client, ws.run_id, "./src/pkg/../pkg/main.py", 1000)
    assert (content.path, content.content, content.truncated) == (
        "src/pkg/main.py",
        "hello\n",
        False,
    )
    assert step_diff(ws.client, ws.run_id, step, 65536).message == "Add main"
    assert ws.readers() == []  # every reader container was removed


def test_read_file_caps_and_rejects_bad_paths(ws: Workspace) -> None:
    init_repo(ws.sandbox)
    ws.sh(
        "head -c 5000 /dev/zero | tr '\\0' 'a' > long.txt"
        " && printf '\\x00\\x01\\x02' > blob.bin && mkdir dir"
        " && ln -s /etc/passwd passwd && touch empty.txt"
    )

    long = read_workspace_file(ws.client, ws.run_id, "long.txt", 100)
    assert long.content == "a" * 100
    assert long.truncated
    assert read_workspace_file(ws.client, ws.run_id, "empty.txt", 100).content == ""

    for path, error in [
        ("../etc/passwd", WorkspaceRequestError),
        ("/etc/passwd", WorkspaceRequestError),
        ("passwd", WorkspaceRequestError),
        ("blob.bin", WorkspaceRequestError),
        ("dir", WorkspaceRequestError),
        (".", WorkspaceRequestError),
        ("missing.py", WorkspaceNotFoundError),
    ]:
        with pytest.raises(error):
            read_workspace_file(ws.client, ws.run_id, path, 100)


def test_unknown_run_has_no_workspace() -> None:
    client = docker.from_env()
    try:
        with pytest.raises(WorkspaceNotFoundError):
            list_tree(client, f"missing-{uuid.uuid4().hex[:12]}")
    finally:
        client.close()


def _gitignore(ws: Workspace) -> bytes:
    result = ws.sandbox.exec("cat .gitignore", 30, 8192)
    return result.stdout.encode()
