"""FastAPI application. Every HTTP and WebSocket route lives under /api."""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import docker
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from pydantic.json_schema import models_json_schema

from app.api import health, runs, workspace
from app.config import get_settings
from app.schemas import CONTRACT_MODELS
from app.store.db import create_tables
from app.store.runs import fail_interrupted_runs, get_run

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

UNEXPECTED_ERROR = (
    "Something went wrong on the server. Try again; if it keeps happening, the server log "
    "has the details."
)


# Label every sandbox and reader container carries; its value is the run's ID.
RUN_LABEL = "devteam.run_id"


def remove_leftover_containers(client: docker.DockerClient) -> list[str]:
    """Removes the sandbox and reader containers of this database's runs, keeping their
    workspace volumes. Returns the names of the removed containers.

    Called at startup, after interrupted runs are failed: no run of this database is in
    progress then, so any such container was left by a server that stopped mid-run.
    Containers of runs this database does not know, such as another server's, are kept.
    """
    removed = []
    for container in client.containers.list(all=True, filters={"label": RUN_LABEL}):
        if get_run(container.labels[RUN_LABEL]) is None:
            continue
        with contextlib.suppress(docker.errors.NotFound):  # removed meanwhile
            container.remove(force=True)
            removed.append(container.name or container.id or "")
    return removed


async def _clean_up_containers() -> None:
    try:
        client = await asyncio.to_thread(docker.from_env)
    except docker.errors.DockerException:
        # The server still starts, and the health check tells the user Docker is missing.
        logger.warning("Docker is not reachable, so leftover run containers were not removed")
        return
    try:
        removed = await asyncio.to_thread(remove_leftover_containers, client)
    finally:
        client.close()
    if removed:
        logger.warning("Removed %d leftover run container(s): %s", len(removed), removed)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    create_tables()
    interrupted = await fail_interrupted_runs()
    if interrupted:
        logger.warning(
            "Marked %d run(s) interrupted by the last shutdown as failed", len(interrupted)
        )
    await _clean_up_containers()
    yield


async def _unexpected_error(request: Request, error: Exception) -> JSONResponse:
    """Any error a route did not turn into an HTTP error: the details go to the log, the
    client gets a readable message and never a trace.

    Starlette re-raises the error after this response is sent, so the server logs it too.
    """
    logger.error("Unexpected error on %s %s", request.method, request.url.path, exc_info=error)
    return JSONResponse({"detail": UNEXPECTED_ERROR}, status_code=500)


def _without_null_defaults(schema: Any) -> Any:
    """`schema` without `"default": null` entries, which FastAPI leaves out of the schemas
    of request bodies."""
    if isinstance(schema, dict):
        return {
            key: _without_null_defaults(value)
            for key, value in schema.items()
            if not (key == "default" and value is None)
        }
    if isinstance(schema, list):
        return [_without_null_defaults(value) for value in schema]
    return schema


def _openapi_with_contracts(app: FastAPI) -> dict[str, Any]:
    """The OpenAPI document, with every contract model included under components."""
    if app.openapi_schema is not None:
        return app.openapi_schema
    schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
    _, contracts = models_json_schema(
        [(model, "validation") for model in CONTRACT_MODELS],
        ref_template="#/components/schemas/{model}",
    )
    components = schema.setdefault("components", {}).setdefault("schemas", {})
    for name, definition in contracts["$defs"].items():
        existing = components.get(name)
        if existing is not None and existing != _without_null_defaults(definition):
            raise RuntimeError(f"Contract schema {name!r} conflicts with a route schema")
        components[name] = definition
    app.openapi_schema = schema
    return schema


def create_app() -> FastAPI:
    app = FastAPI(
        title="AI Software Development Team",
        version="0.1.0",
        lifespan=lifespan,
        separate_input_output_schemas=False,
    )
    app.add_exception_handler(Exception, _unexpected_error)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=get_settings().cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router, prefix="/api")
    app.include_router(runs.router, prefix="/api")
    app.include_router(workspace.router, prefix="/api")
    app.openapi = lambda: _openapi_with_contracts(app)  # type: ignore[method-assign]
    return app


app = create_app()
