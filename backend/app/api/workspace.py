"""A run's files, per-step diffs and zip download, during the run and after it.

These routes are plain `def` functions, so FastAPI runs them in its thread pool and the
blocking Docker calls never hold up the event loop.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import docker
from docker import DockerClient
from fastapi import APIRouter, HTTPException, Response, status

from app.api.runs import RUN_NOT_FOUND
from app.sandbox.workspace import (
    WorkspaceNotFoundError,
    WorkspaceRequestError,
    archive_workspace,
    list_tree,
    read_workspace_file,
    step_diff,
)
from app.schemas.run import FileContent, FileEntry, Run, StepDiff
from app.store import runs

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/runs")

# Enough for any source file a reader looks at in the UI; longer files are cut.
FILE_MAX_BYTES = 256 * 1024
DIFF_MAX_BYTES = 256 * 1024
DOWNLOAD_MAX_BYTES = 64 * 1024 * 1024

DOCKER_UNAVAILABLE = (
    "The server cannot reach Docker, where the project files are kept. Check that Docker is "
    "running on the server."
)
SANDBOX_IMAGE_MISSING = (
    "The server is missing the sandbox image needed to open the project files. Ask whoever "
    "runs the server to build it."
)

Responses = dict[int | str, dict[str, Any]]

_NOT_FOUND: Responses = {
    status.HTTP_404_NOT_FOUND: {"description": "No such run, workspace, file or step"}
}
_UNAVAILABLE: Responses = {
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "description": "Docker or the sandbox image is not available on the server"
    }
}
_BAD_REQUEST: Responses = {
    status.HTTP_400_BAD_REQUEST: {
        "description": "The file cannot be shown, for example a binary file or a path "
        "outside the workspace"
    }
}


@contextmanager
def _workspace(run_id: str) -> Iterator[tuple[Run, DockerClient]]:
    """An existing run and a Docker client; maps workspace problems to readable HTTP errors."""
    run = runs.get_run(run_id)
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND)
    try:
        client = docker.from_env()
    except docker.errors.DockerException:
        logger.exception("could not connect to Docker")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, DOCKER_UNAVAILABLE) from None
    try:
        yield run, client
    except WorkspaceNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except WorkspaceRequestError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    except docker.errors.ImageNotFound:
        logger.exception("the sandbox image is missing")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, SANDBOX_IMAGE_MISSING) from None
    finally:
        client.close()


@router.get("/{run_id}/files", responses={**_NOT_FOUND, **_BAD_REQUEST, **_UNAVAILABLE})
def list_files(run_id: str) -> list[FileEntry]:
    """Every folder and file in the run's workspace, sorted by path."""
    with _workspace(run_id) as (_, client):
        return list_tree(client, run_id)


@router.get("/{run_id}/files/{path:path}", responses={**_NOT_FOUND, **_BAD_REQUEST, **_UNAVAILABLE})
def get_file(run_id: str, path: str) -> FileContent:
    """A text file from the run's workspace. Files over 256 KiB are cut, with `truncated` set."""
    with _workspace(run_id) as (_, client):
        return read_workspace_file(client, run_id, path, FILE_MAX_BYTES)


@router.get("/{run_id}/diff/{commit}", responses={**_NOT_FOUND, **_UNAVAILABLE})
def get_step_diff(run_id: str, commit: str) -> StepDiff:
    """What one step changed. Diffs over 256 KiB keep their start and end."""
    with _workspace(run_id) as (_, client):
        return step_diff(client, run_id, commit, DIFF_MAX_BYTES)


def download_name(run: Run) -> str:
    """The zip's file name, from when the run started, since the run ID means nothing to a
    reader."""
    return f"project-{run.created_at:%Y-%m-%d-%H%M%S}.zip"


@router.get(
    "/{run_id}/download",
    response_class=Response,
    responses={
        status.HTTP_200_OK: {
            "description": "The workspace as a zip, without .git, dependencies and caches",
            "content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}},
        },
        **_NOT_FOUND,
        **_BAD_REQUEST,
        **_UNAVAILABLE,
    },
)
def download_workspace(run_id: str) -> Response:
    """The run's workspace as a zip file, at most 64 MiB."""
    with _workspace(run_id) as (run, client):
        archive = archive_workspace(client, run_id, DOWNLOAD_MAX_BYTES)
    return Response(
        archive,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{download_name(run)}"'},
    )
