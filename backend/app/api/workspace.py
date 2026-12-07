"""A run's files and per-step diffs, during the run and after it.

These routes are plain `def` functions, so FastAPI runs them in its thread pool and the
blocking Docker calls never hold up the event loop.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import docker
from docker import DockerClient
from fastapi import APIRouter, HTTPException, status

from app.api.runs import RUN_NOT_FOUND
from app.sandbox.workspace import (
    WorkspaceNotFoundError,
    WorkspaceRequestError,
    list_tree,
    read_workspace_file,
    step_diff,
)
from app.schemas.run import FileContent, FileEntry, StepDiff
from app.store import runs

router = APIRouter(prefix="/runs")

# Enough for any source file a reader looks at in the UI; longer files are cut.
FILE_MAX_BYTES = 256 * 1024
DIFF_MAX_BYTES = 256 * 1024

Responses = dict[int | str, dict[str, Any]]

_NOT_FOUND: Responses = {
    status.HTTP_404_NOT_FOUND: {"description": "No such run, workspace, file or step"}
}
_BAD_REQUEST: Responses = {
    status.HTTP_400_BAD_REQUEST: {
        "description": "The file cannot be shown, for example a binary file or a path "
        "outside the workspace"
    }
}


@contextmanager
def _workspace(run_id: str) -> Iterator[DockerClient]:
    """A Docker client for an existing run; maps workspace problems to readable HTTP errors."""
    if runs.get_run(run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, RUN_NOT_FOUND)
    client = docker.from_env()
    try:
        yield client
    except WorkspaceNotFoundError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(error)) from None
    except WorkspaceRequestError as error:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(error)) from None
    finally:
        client.close()


@router.get("/{run_id}/files", responses={**_NOT_FOUND, **_BAD_REQUEST})
def list_files(run_id: str) -> list[FileEntry]:
    """Every folder and file in the run's workspace, sorted by path."""
    with _workspace(run_id) as client:
        return list_tree(client, run_id)


@router.get("/{run_id}/files/{path:path}", responses={**_NOT_FOUND, **_BAD_REQUEST})
def get_file(run_id: str, path: str) -> FileContent:
    """A text file from the run's workspace. Files over 256 KiB are cut, with `truncated` set."""
    with _workspace(run_id) as client:
        return read_workspace_file(client, run_id, path, FILE_MAX_BYTES)


@router.get("/{run_id}/diff/{commit}", responses=_NOT_FOUND)
def get_step_diff(run_id: str, commit: str) -> StepDiff:
    """What one step changed. Diffs over 256 KiB keep their start and end."""
    with _workspace(run_id) as client:
        return step_diff(client, run_id, commit, DIFF_MAX_BYTES)
