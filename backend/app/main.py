from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import create_api_router
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.database.connection import ensure_local_databases
from app.database.repository import ReadOnlyRepository
from app.database.schema_introspector import SchemaIntrospector
from app.services.audit_service import AuditAndDefinitionsService
from app.services.orchestrator import QueryOrchestrator

logger = configure_logging()


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        ensure_local_databases(cfg)
        logger.info("Initialized Text-to-SQL API (db=%s, provider=%s)", cfg.db_backend, cfg.llm_provider)
        yield

    app = FastAPI(
        title="Text-to-SQL with a Clarification Engine",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "OPTIONS"],
        allow_headers=["*"],
    )

    ensure_local_databases(cfg)
    introspector = SchemaIntrospector(cfg)
    repository = ReadOnlyRepository(cfg)
    audit_service = AuditAndDefinitionsService(cfg)
    orchestrator = QueryOrchestrator(cfg, introspector, repository, audit_service)

    app.state.settings = cfg
    app.state.introspector = introspector
    app.state.repository = repository
    app.state.audit_service = audit_service
    app.state.orchestrator = orchestrator

    @app.exception_handler(Exception)
    async def safe_exception_handler(request, exc: Exception):
        # Never leak stack traces, DSNs, or secrets to the UI (PRD Section 8.2 / FR-12)
        logger.exception("Unhandled error on %s", request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": "An unexpected internal error occurred. Please retry or check server logs."},
        )

    app.include_router(create_api_router())

    # Serve the Vite production build from the same free Render web service.
    frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")

    return app


app = create_app()
