import contextlib
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass

import docker
import pytest
from fastapi.testclient import TestClient

from app.api import workspace as workspace_api
from app.api.runs import RUN_NOT_FOUND
from app.config import get_settings
from app.main import create_app
from app.sandbox.container import Sandbox, volume_name
from app.sandbox.workspace import commit_step, init_repo
from app.schemas.run import RunCreate
from app.store import runs


@dataclass
class LiveRun:
    api: TestClient
    run_id: str
    sandbox: Sandbox
    step: str


@pytest.fixture
def api() -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


@pytest.fixture
def live_run(api: TestClient) -> Iterator[LiveRun]:
    run_id = runs.create_run(RunCreate(idea="A command line calculator")).id
    client = docker.from_env()
    box = Sandbox.create(client, get_settings(), run_id)
    try:
        init_repo(box)
        script = (
            "mkdir -p src && printf 'def add(a, b):\\n    return a + b\\n' > src/calc.py"
            " && printf '\\x00\\x01' > logo.bin"
            " && head -c 3000 /dev/zero | tr '\\0' 'a' > long.txt"
        )
        assert box.exec(script, 30, 4096).exit_code == 0
        step = commit_step(box, "Engineer 1: add calc")
        assert step is not None
        yield LiveRun(api, run_id, box, step)
    finally:
        with contextlib.suppress(docker.errors.NotFound):  # a test may remove it itself
            box.remove()
        client.volumes.get(volume_name(run_id)).remove(force=True)
        client.close()


def _check_browsing(run: LiveRun) -> None:
    files = run.api.get(f"/api/runs/{run.run_id}/files")
    assert files.status_code == 200
    paths = {(entry["path"], entry["type"]) for entry in files.json()}
    assert {("src", "dir"), ("src/calc.py", "file"), (".gitignore", "file")} <= paths
    assert not any(path.startswith(".git/") for path, _ in paths)

    content = run.api.get(f"/api/runs/{run.run_id}/files/src/calc.py")
    assert content.status_code == 200
    assert content.json() == {
        "path": "src/calc.py",
        "content": "def add(a, b):\n    return a + b\n",
        "truncated": False,
    }

    diff = run.api.get(f"/api/runs/{run.run_id}/diff/{run.step}")
    assert diff.status_code == 200
    body = diff.json()
    assert body["commit"] == run.step
    assert body["message"] == "Engineer 1: add calc"
    assert "+def add(a, b):" in body["diff"]
    assert body["truncated"] is False


@pytest.mark.docker
def test_browsing_a_live_run(live_run: LiveRun) -> None:
    _check_browsing(live_run)


@pytest.mark.docker
def test_browsing_a_finished_run(live_run: LiveRun) -> None:
    live_run.sandbox.remove()
    _check_browsing(live_run)


@pytest.mark.docker
def test_file_errors_are_readable(live_run: LiveRun, monkeypatch: pytest.MonkeyPatch) -> None:
    base = f"/api/runs/{live_run.run_id}"
    cases = [
        ("files/logo.bin", 400, "logo.bin is a binary file and cannot be shown."),
        ("files/src", 400, "src is a folder, not a file."),
        ("files/missing.py", 404, "missing.py does not exist."),
        ("files/..%2F..%2Fetc%2Fpasswd", 400, None),
        ("diff/" + "0" * 40, 404, None),
        ("diff/not-a-commit", 404, None),
    ]
    for path, code, detail in cases:
        response = live_run.api.get(f"{base}/{path}")
        assert response.status_code == code, (path, response.text)
        if detail is not None:
            assert response.json() == {"detail": detail}

    monkeypatch.setattr(workspace_api, "FILE_MAX_BYTES", 1000)
    long = live_run.api.get(f"{base}/files/long.txt").json()
    assert long["truncated"] is True
    assert long["content"] == "a" * 1000


@pytest.mark.docker
def test_run_without_workspace_is_404(api: TestClient) -> None:
    run_id = runs.create_run(RunCreate(idea="A command line calculator")).id
    response = api.get(f"/api/runs/{run_id}/files")
    assert response.status_code == 404
    assert response.json() == {"detail": "This run has no workspace."}


def test_unknown_run_is_404_everywhere(api: TestClient) -> None:
    for path in ("files", "files/a.py", "diff/abc1234", "download"):
        response = api.get(f"/api/runs/missing/{path}")
        assert response.status_code == 404
        assert response.json() == {"detail": RUN_NOT_FOUND}


def _download(run: LiveRun) -> zipfile.ZipFile:
    response = run.api.get(f"/api/runs/{run.run_id}/download")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    disposition = response.headers["content-disposition"]
    assert re.fullmatch(r'attachment; filename="project-\d{4}-\d{2}-\d{2}-\d{6}\.zip"', disposition)
    assert run.run_id not in disposition
    return zipfile.ZipFile(io.BytesIO(response.content))


@pytest.mark.docker
def test_download_leaves_out_git_dependencies_and_caches(live_run: LiveRun) -> None:
    script = (
        "mkdir -p node_modules/left-pad src/__pycache__ .venv/bin venv .pytest_cache"
        " && echo x > node_modules/left-pad/index.js"
        " && echo x > src/__pycache__/calc.cpython-312.pyc"
        " && echo x > .venv/bin/python && echo x > venv/pyvenv.cfg"
        " && echo x > .pytest_cache/README.md"
        " && ln -s /etc/passwd src/passwd-link && ln -s /etc src/etc-link"
    )
    assert live_run.sandbox.exec(script, 30, 4096).exit_code == 0

    archive = _download(live_run)
    assert sorted(archive.namelist()) == [".gitignore", "logo.bin", "long.txt", "src/calc.py"]
    assert archive.read("src/calc.py") == b"def add(a, b):\n    return a + b\n"
    assert archive.read("logo.bin") == b"\x00\x01"

    live_run.sandbox.remove()
    assert sorted(_download(live_run).namelist()) == sorted(archive.namelist())


@pytest.mark.docker
def test_download_too_large_is_400(live_run: LiveRun, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace_api, "DOWNLOAD_MAX_BYTES", 200)
    response = live_run.api.get(f"/api/runs/{live_run.run_id}/download")
    assert response.status_code == 400
    assert "too large to download" in response.json()["detail"]


@pytest.mark.docker
def test_download_without_workspace_is_404(api: TestClient) -> None:
    run_id = runs.create_run(RunCreate(idea="A command line calculator")).id
    response = api.get(f"/api/runs/{run_id}/download")
    assert response.status_code == 404
    assert response.json() == {"detail": "This run has no workspace."}
