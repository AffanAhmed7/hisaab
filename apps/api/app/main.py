"""Application factory. Run with: uvicorn --factory app.main:create_app

`create_app(settings)` makes tests and multiple configurations trivial; nothing is built at
import time.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from pydantic.json_schema import models_json_schema

from app.api.middleware import RequestIdMiddleware
from app.api.routes import audits, meta
from app.container import build_container
from app.core.config import Settings
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.infra.blobs import BlobStore
from app.schemas import events as ev


def create_app(settings: Settings | None = None, *, blobs: BlobStore | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with build_container(settings, blobs=blobs) as container:
            app.state.container = container
            yield

    app = FastAPI(
        title="Hisaab API",
        version="0.2.0",
        description="Agentic auditing of Pakistani electricity bills.",
        lifespan=lifespan,
        docs_url="/docs" if settings.env != "prod" else None,
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "Last-Event-ID", "X-Request-ID"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)
    app.include_router(meta.router)
    app.include_router(audits.router)
    _add_event_schemas(app)
    return app


def _add_event_schemas(app: FastAPI) -> None:
    """Publish the SSE event models in OpenAPI so frontend types are generated, not hand-written."""
    models: list[type[BaseModel]] = [
        ev.ProgressEvent,
        ev.FindingEvent,
        ev.TokenEvent,
        ev.InterruptEvent,
        ev.DoneEvent,
        ev.ErrorEvent,
    ]

    def openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi

        schema = get_openapi(
            title=app.title, version=app.version, description=app.description, routes=app.routes
        )
        _, defs = models_json_schema(
            [(m, "serialization") for m in models], ref_template="#/components/schemas/{model}"
        )
        comps = schema.setdefault("components", {}).setdefault("schemas", {})
        comps.update(defs.get("$defs", {}))
        comps["AuditEvent"] = {
            "oneOf": [{"$ref": f"#/components/schemas/{m.__name__}"} for m in models],
            "discriminator": {
                "propertyName": "type",
                "mapping": {
                    m.model_fields["type"].default: f"#/components/schemas/{m.__name__}"
                    for m in models
                },
            },
        }
        app.openapi_schema = schema
        return schema

    app.openapi = openapi  # type: ignore[method-assign]
