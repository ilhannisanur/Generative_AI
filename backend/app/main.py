"""FastAPI application. Every HTTP and WebSocket route lives under /api."""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from pydantic.json_schema import models_json_schema

from app.api import health, runs, workspace
from app.config import get_settings
from app.schemas import CONTRACT_MODELS
from app.store.db import create_tables
from app.store.runs import fail_interrupted_runs

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    create_tables()
    interrupted = await fail_interrupted_runs()
    if interrupted:
        logger.warning(
            "Marked %d run(s) interrupted by the last shutdown as failed", len(interrupted)
        )
    yield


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
        if existing is not None and existing != definition:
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
