import urllib.request
import uuid
from collections.abc import Iterator

import docker
import pytest

from app.config import get_settings
from app.sandbox.container import PREVIEW_PORT, Sandbox, _CappedBuffer, volume_name


def test_capped_buffer_keeps_everything_under_limit() -> None:
    buffer = _CappedBuffer(10)
    buffer.write(b"abc")
    buffer.write(b"de")
    assert buffer.text() == "abcde"
    assert not buffer.truncated


def test_capped_buffer_keeps_head_and_tail() -> None:
    buffer = _CappedBuffer(8)
    for chunk in (b"0123", b"4567", b"89ab"):
        buffer.write(chunk)
    assert buffer.truncated
    assert buffer.total == 12
    assert buffer.text() == "0123\n[... 4 bytes omitted ...]\n89ab"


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


@pytest.mark.docker
def test_exec_returns_output_and_exit_code(sandbox: Sandbox) -> None:
    result = sandbox.exec("echo hello; echo oops >&2; exit 3", timeout_s=30, max_output_bytes=4096)
    assert result.exit_code == 3
    assert result.stdout == "hello\n"
    assert result.stderr == "oops\n"
    assert not result.timed_out
    assert not result.truncated


@pytest.mark.docker
def test_exec_runs_as_non_root_in_workspace(sandbox: Sandbox) -> None:
    result = sandbox.exec("id -un; pwd", timeout_s=30, max_output_bytes=4096)
    assert result.stdout.split() == ["sandbox", "/workspace"]


@pytest.mark.docker
def test_only_workspace_and_tmp_are_writable(sandbox: Sandbox) -> None:
    assert sandbox.exec("touch /workspace/a /tmp/b", 30, 4096).exit_code == 0
    assert sandbox.exec("touch /usr/local/c", 30, 4096).exit_code != 0


@pytest.mark.docker
def test_exec_times_out(sandbox: Sandbox) -> None:
    result = sandbox.exec("sleep 30", timeout_s=1, max_output_bytes=4096)
    assert result.timed_out


@pytest.mark.docker
def test_exec_caps_large_output(sandbox: Sandbox) -> None:
    result = sandbox.exec("head -c 100000 /dev/zero | tr '\\0' x", 30, max_output_bytes=1000)
    assert result.truncated
    assert len(result.stdout.encode()) < 1100


@pytest.mark.docker
def test_toolchains_are_installed(sandbox: Sandbox) -> None:
    result = sandbox.exec("python --version && node --version && git --version", 30, 4096)
    assert result.exit_code == 0, result.stderr


# Prints the real uid of every process whose command line runs http.server.
SERVER_UIDS = """python -c '
import pathlib
for proc in pathlib.Path("/proc").glob("[0-9]*"):
    try:
        args = (proc / "cmdline").read_bytes().split(b"\\0")
        status = (proc / "status").read_text()
    except OSError:
        continue
    if b"http.server" in args:
        print(next(line.split()[1] for line in status.splitlines() if line.startswith("Uid:")))
'"""


@pytest.mark.docker
def test_preview_port_is_published_on_loopback_only(sandbox: Sandbox) -> None:
    port = sandbox.preview_host_port()
    assert port > 0
    sandbox._container.reload()
    bindings = sandbox._container.ports[f"{PREVIEW_PORT}/tcp"]
    assert bindings is not None
    (binding,) = bindings
    assert binding["HostIp"] == "127.0.0.1"


@pytest.mark.docker
def test_preview_serves_the_workspace_on_the_published_port(sandbox: Sandbox) -> None:
    page = "<!doctype html><title>Preview</title><h1>Built by the team</h1>"
    assert sandbox.exec(f"printf '%s' '{page}' > index.html", 30, 4096).exit_code == 0

    sandbox.start_preview()

    url = f"http://127.0.0.1:{sandbox.preview_host_port()}/index.html"
    with urllib.request.urlopen(url, timeout=10) as response:
        assert response.status == 200
        assert response.read().decode() == page
    # The server runs as the non-root sandbox user (uid 1000), like every agent command.
    uids = sandbox.exec(SERVER_UIDS, 30, 4096)
    assert uids.exit_code == 0, uids.stderr
    assert uids.stdout.split() == ["1000"]
