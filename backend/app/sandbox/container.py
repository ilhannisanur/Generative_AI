"""Per-run Docker sandbox in which all agent commands and generated code run.

Each run gets one container from the sandbox image and one named volume mounted at
/workspace. The root filesystem is read-only; /workspace is the only persistent writable
location (/tmp and the home directory are small tmpfs mounts so tools like pip work).
The volume outlives the container so a finished run's files can still be browsed.

The container's preview port is published on this machine's loopback interface only, on a
port Docker picks, so the API can show a web page the agents built while the container
exists. Nothing listens on it until `start_preview` runs.

The Docker SDK is blocking; async callers wrap these calls in `asyncio.to_thread`.
"""

from __future__ import annotations

import shlex
import time
from dataclasses import dataclass

import docker
from docker.models.containers import Container

from app.config import Settings

WORKSPACE = "/workspace"
SANDBOX_USER = "sandbox"
TIMEOUT_EXIT_CODE = 124  # `timeout` exits 124 on timeout, 137 if it had to SIGKILL
KILLED_EXIT_CODE = 137
KILL_GRACE_SECONDS = 5

# The port the preview server listens on inside the container.
PREVIEW_PORT = 8000
PREVIEW_PORT_KEY = f"{PREVIEW_PORT}/tcp"
PREVIEW_READY_TIMEOUT_S = 10
# Waits inside the container until the preview server accepts connections.
_PREVIEW_READY_CHECK = f"""
import socket, sys, time
deadline = time.monotonic() + {PREVIEW_READY_TIMEOUT_S}
while time.monotonic() < deadline:
    try:
        socket.create_connection(("127.0.0.1", {PREVIEW_PORT}), timeout=1).close()
        sys.exit(0)
    except OSError:
        time.sleep(0.2)
sys.exit(1)
"""


@dataclass(frozen=True)
class CommandResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool
    truncated: bool


class _CappedBuffer:
    """Keeps the first and last `limit // 2` bytes of a stream and counts the rest."""

    def __init__(self, limit: int) -> None:
        self._half = limit // 2
        self._head = bytearray()
        self._tail = bytearray()
        self.total = 0

    def write(self, chunk: bytes) -> None:
        self.total += len(chunk)
        room = self._half - len(self._head)
        if room > 0:
            self._head += chunk[:room]
            chunk = chunk[room:]
        if chunk:
            self._tail += chunk
            if len(self._tail) > self._half:
                del self._tail[: len(self._tail) - self._half]

    @property
    def truncated(self) -> bool:
        return self.total > len(self._head) + len(self._tail)

    def text(self) -> str:
        head = self._head.decode("utf-8", errors="replace")
        tail = self._tail.decode("utf-8", errors="replace")
        if not self.truncated:
            return head + tail
        omitted = self.total - len(self._head) - len(self._tail)
        return f"{head}\n[... {omitted} bytes omitted ...]\n{tail}"


def volume_name(run_id: str) -> str:
    return f"devteam-ws-{run_id}"


def container_name(run_id: str) -> str:
    return f"devteam-run-{run_id}"


class Sandbox:
    def __init__(self, client: docker.DockerClient, container: Container) -> None:
        self._client = client
        self._container = container

    @classmethod
    def create(cls, client: docker.DockerClient, settings: Settings, run_id: str) -> Sandbox:
        """Start the sandbox container for a run, creating its workspace volume if needed."""
        container = client.containers.run(
            settings.sandbox_image,
            name=container_name(run_id),
            detach=True,
            init=True,
            user=SANDBOX_USER,
            working_dir=WORKSPACE,
            volumes={volume_name(run_id): {"bind": WORKSPACE, "mode": "rw"}},
            read_only=True,
            tmpfs={
                "/tmp": "rw,size=256m",  # noqa: S108  (container path, not the host's)
                f"/home/{SANDBOX_USER}": "rw,size=512m,uid=1000,gid=1000",
            },
            mem_limit=settings.sandbox_memory_limit,
            nano_cpus=int(settings.sandbox_cpus * 1_000_000_000),
            pids_limit=settings.sandbox_pids_limit,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            labels={"devteam.run_id": run_id},
            # Loopback only, like the API itself: reachable from this machine, not the network.
            # Host port 0 lets Docker pick a free one.
            ports={PREVIEW_PORT_KEY: ("127.0.0.1", 0)},
        )
        return cls(client, container)

    @classmethod
    def attach(cls, client: docker.DockerClient, run_id: str) -> Sandbox:
        """Return the running sandbox of a run; raises docker.errors.NotFound if absent."""
        return cls(client, client.containers.get(container_name(run_id)))

    def exec(self, command: str, timeout_s: int, max_output_bytes: int) -> CommandResult:
        """Run a shell command in /workspace as the sandbox user.

        The command is killed after `timeout_s` seconds. stdout and stderr are each
        capped at `max_output_bytes // 2` bytes, keeping the beginning and the end.
        """
        if timeout_s < 1:
            raise ValueError("timeout_s must be at least 1")
        wrapped = [
            "timeout",
            f"--kill-after={KILL_GRACE_SECONDS}",
            f"{timeout_s}",
            "bash",
            "-c",
            command,
        ]
        api = self._client.api
        exec_id = api.exec_create(
            self._container.id, wrapped, workdir=WORKSPACE, user=SANDBOX_USER
        )["Id"]
        stdout = _CappedBuffer(max_output_bytes // 2)
        stderr = _CappedBuffer(max_output_bytes // 2)
        started = time.monotonic()
        for out_chunk, err_chunk in api.exec_start(exec_id, stream=True, demux=True):
            if out_chunk:
                stdout.write(out_chunk)
            if err_chunk:
                stderr.write(err_chunk)
        elapsed = time.monotonic() - started
        exit_code = api.exec_inspect(exec_id)["ExitCode"]
        if exit_code is None:
            raise RuntimeError(
                f"Sandbox command did not report an exit code: {shlex.join(wrapped)}"
            )
        return CommandResult(
            exit_code=exit_code,
            stdout=stdout.text(),
            stderr=stderr.text(),
            timed_out=exit_code == TIMEOUT_EXIT_CODE
            or (exit_code == KILLED_EXIT_CODE and elapsed >= timeout_s),
            truncated=stdout.truncated or stderr.truncated,
        )

    def start_preview(self) -> None:
        """Serve /workspace over HTTP on PREVIEW_PORT, as the sandbox user, until the
        container is removed. Returns once the server accepts connections; raises
        RuntimeError when it does not within PREVIEW_READY_TIMEOUT_S seconds."""
        server = [
            "python",
            "-m",
            "http.server",
            str(PREVIEW_PORT),
            "--bind",
            "0.0.0.0",  # noqa: S104  (inside the container; published on loopback only)
            "--directory",
            WORKSPACE,
        ]
        api = self._client.api
        exec_id = api.exec_create(self._container.id, server, workdir=WORKSPACE, user=SANDBOX_USER)[
            "Id"
        ]
        api.exec_start(exec_id, detach=True)
        ready = self.exec(
            f"python -c {shlex.quote(_PREVIEW_READY_CHECK)}",
            PREVIEW_READY_TIMEOUT_S + KILL_GRACE_SECONDS,
            4096,
        )
        if ready.exit_code != 0:
            raise RuntimeError(
                f"The preview server did not start within {PREVIEW_READY_TIMEOUT_S} s "
                f"(exit code {ready.exit_code}): {ready.stderr.strip()[:500]}"
            )

    def preview_host_port(self) -> int:
        """The port on this machine's loopback interface that reaches PREVIEW_PORT."""
        self._container.reload()
        bindings = self._container.ports.get(PREVIEW_PORT_KEY)
        if not bindings:
            raise RuntimeError(f"The sandbox container does not publish port {PREVIEW_PORT}")
        return int(bindings[0]["HostPort"])

    def remove(self) -> None:
        """Stop and delete the container. The workspace volume is kept."""
        self._container.remove(force=True)


def daemon_reachable(client: docker.DockerClient) -> bool:
    return bool(client.ping())


def image_present(client: docker.DockerClient, image: str) -> bool:
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        return False
    return True
