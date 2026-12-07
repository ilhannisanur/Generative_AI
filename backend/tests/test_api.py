import docker
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.schemas import CONTRACT_MODELS


def _raise_docker_unavailable() -> docker.DockerClient:
    raise docker.errors.DockerException("daemon not running")


def test_health_reports_unavailable_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docker, "from_env", _raise_docker_unavailable)
    with TestClient(create_app()) as client:
        response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json() == {
        "database": True,
        "sandbox_daemon": False,
        "sandbox_image": False,
    }


@pytest.mark.docker
def test_health_ok_with_docker_and_image() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"database": True, "sandbox_daemon": True, "sandbox_image": True}


def test_openapi_publishes_every_contract_model() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    for model in CONTRACT_MODELS:
        assert model.__name__ in schemas
    assert "ToolCall" in schemas  # event payloads are reachable through Event
