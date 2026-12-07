import logging

import docker
import pytest
from fastapi.testclient import TestClient

from app.api import workspace as workspace_api
from app.main import UNEXPECTED_ERROR, create_app
from app.schemas.run import RunCreate
from app.store import runs


def test_unexpected_errors_are_logged_and_answered_readably(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app = create_app()

    @app.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail")

    # The error is still raised to the server after the response; do not raise it here.
    with TestClient(app, raise_server_exceptions=False) as client, caplog.at_level(logging.ERROR):
        response = client.get("/api/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": UNEXPECTED_ERROR}
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text
    logged = [r for r in caplog.records if r.getMessage() == "Unexpected error on GET /api/boom"]
    assert logged
    assert logged[0].exc_info is not None
    assert "secret internal detail" in str(logged[0].exc_info[1])


def test_workspace_routes_without_docker_are_503(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_docker() -> None:
        raise docker.errors.DockerException("Error while fetching server API version")

    monkeypatch.setattr(docker, "from_env", no_docker)
    with TestClient(create_app()) as client:
        run_id = runs.create_run(RunCreate(idea="A command line calculator")).id
        for path in ("files", "files/a.py", "diff/abc1234", "download"):
            response = client.get(f"/api/runs/{run_id}/{path}")
            assert response.status_code == 503, path
            assert response.json() == {"detail": workspace_api.DOCKER_UNAVAILABLE}


def test_missing_sandbox_image_is_503(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeClient:
        def close(self) -> None:
            pass

    def no_image(*args: object) -> None:
        raise docker.errors.ImageNotFound("No such image: devteam-sandbox:latest")

    monkeypatch.setattr(workspace_api, "list_tree", no_image)
    with TestClient(create_app()) as client:
        # After startup, which uses the real Docker client to clean up.
        monkeypatch.setattr(docker, "from_env", FakeClient)
        run_id = runs.create_run(RunCreate(idea="A command line calculator")).id
        response = client.get(f"/api/runs/{run_id}/files")
    assert response.status_code == 503
    assert response.json() == {"detail": workspace_api.SANDBOX_IMAGE_MISSING}
