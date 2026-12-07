"""Startup removes the containers a server left behind when it stopped mid-run."""

import contextlib
import logging
import uuid
from collections.abc import Iterator

import docker
import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import create_app
from app.sandbox.container import Sandbox, container_name, volume_name
from app.schemas.run import RunCreate
from app.store import runs
from app.store.db import create_tables


@pytest.fixture
def client() -> Iterator[docker.DockerClient]:
    docker_client = docker.from_env()
    yield docker_client
    docker_client.close()


def _exists(client: docker.DockerClient, name: str) -> bool:
    try:
        client.containers.get(name)
    except docker.errors.NotFound:
        return False
    return True


@pytest.mark.docker
def test_startup_removes_containers_of_interrupted_runs(client: docker.DockerClient) -> None:
    create_tables()
    interrupted = runs.create_run(RunCreate(idea="A command line calculator")).id
    unknown = f"test-{uuid.uuid4().hex[:12]}"  # a run of another server's database
    try:
        Sandbox.create(client, get_settings(), interrupted)
        Sandbox.create(client, get_settings(), unknown)

        with TestClient(create_app()):
            pass

        assert not _exists(client, container_name(interrupted))
        client.volumes.get(volume_name(interrupted))  # the files stay browsable
        assert _exists(client, container_name(unknown))
        run = runs.get_run(interrupted)
        assert run is not None
        assert run.status == "failed"
    finally:
        for run_id in (interrupted, unknown):
            with contextlib.suppress(docker.errors.NotFound):
                client.containers.get(container_name(run_id)).remove(force=True)
            with contextlib.suppress(docker.errors.NotFound):
                client.volumes.get(volume_name(run_id)).remove(force=True)


def test_startup_without_docker_still_starts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_docker() -> None:
        raise docker.errors.DockerException("Error while fetching server API version")

    monkeypatch.setattr(docker, "from_env", no_docker)
    with caplog.at_level(logging.WARNING), TestClient(create_app()) as api:
        assert api.get("/api/runs").status_code == 200
    assert "leftover run containers were not removed" in caplog.text
