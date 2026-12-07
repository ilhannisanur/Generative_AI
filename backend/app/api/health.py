import logging

import docker
from fastapi import APIRouter, Response, status
from sqlalchemy.exc import SQLAlchemyError

from app.config import get_settings
from app.sandbox.container import daemon_reachable, image_present
from app.schemas.run import HealthStatus
from app.store.db import database_reachable

logger = logging.getLogger(__name__)

router = APIRouter()


def _check_database() -> bool:
    try:
        return database_reachable()
    except SQLAlchemyError:
        logger.exception("Health check: database unreachable")
        return False


def _check_sandbox() -> tuple[bool, bool]:
    """Returns (daemon reachable, sandbox image present)."""
    try:
        client = docker.from_env()
    except docker.errors.DockerException:
        logger.exception("Health check: Docker daemon unreachable")
        return False, False
    try:
        if not daemon_reachable(client):
            return False, False
        return True, image_present(client, get_settings().sandbox_image)
    except docker.errors.DockerException:
        logger.exception("Health check: Docker daemon error")
        return False, False
    finally:
        client.close()


@router.get(
    "/health",
    response_model=HealthStatus,
    responses={503: {"model": HealthStatus, "description": "Something is not ready"}},
)
def health(response: Response) -> HealthStatus:
    """Reports whether the database and the sandbox are ready. 503 if anything is not."""
    daemon, image = _check_sandbox()
    result = HealthStatus(database=_check_database(), sandbox_daemon=daemon, sandbox_image=image)
    if not (result.database and result.sandbox_daemon and result.sandbox_image):
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return result
