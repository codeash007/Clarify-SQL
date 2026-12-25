from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.core.security import InMemoryRateLimiter
from app.models.response import (
    AskRequest,
    BusinessDefinitionItem,
    BusinessDefinitionUpdate,
    ClarifyRequest,
    SchemaResponse,
    SettingsUpdateRequest,
    TurnResponse,
)

STARTER_PROMPTS = [
    "How many orders were placed last month?",
    "Show me our lost customers.",
    "Who are our best customers?",
    "How many new customers signed up last month?",
    "Compare monthly order count for the last six months.",
    "Show payment success and failure counts by month.",
    "Which customers are most likely to leave next month?",
]


def create_api_router() -> APIRouter:
    router = APIRouter(prefix="/api")
    limiter = InMemoryRateLimiter(max_requests=120, window_seconds=60)

    def _check_rate(request: Request) -> None:
        client_ip = request.client.host if request.client else "local"
        if not limiter.allow(client_ip):
            raise HTTPException(status_code=429, detail="Rate limit exceeded. Please wait a moment and try again.")

    @router.get("/health")
    def health(request: Request) -> dict[str, Any]:
        settings = request.app.state.settings
        repo = request.app.state.repository
        conn_status = repo.test_connection()
        return {
            "status": "ok" if conn_status.get("ok") else "degraded",
            "app_env": settings.app_env,
            "db": conn_status,
            "is_demo_data": settings.db_backend == "sqlite",
            "llm_provider": settings.llm_provider,
            "providers": {
                "mock": {"configured": True, "model": "deterministic-local"},
                "gemini": {"configured": settings.has_api_key("gemini"), "model": settings.gemini_model},
                "openai": {"configured": settings.has_api_key("openai"), "model": settings.openai_model},
                "groq": {"configured": settings.has_api_key("groq"), "model": settings.groq_model},
            },
            "starter_prompts": STARTER_PROMPTS,
        }

    @router.post("/ask", response_model=TurnResponse)
    async def ask(payload: AskRequest, request: Request) -> TurnResponse:
        _check_rate(request)
        orchestrator = request.app.state.orchestrator
        return await orchestrator.handle_ask(
            question=payload.question,
            conversation_id=payload.conversation_id,
            mode=payload.mode,
        )

    @router.post("/clarify", response_model=TurnResponse)
    async def clarify(payload: ClarifyRequest, request: Request) -> TurnResponse:
        _check_rate(request)
        orchestrator = request.app.state.orchestrator
        return await orchestrator.handle_clarify(
            conversation_id=payload.conversation_id,
            answer=payload.answer,
            use_default=payload.use_default,
        )

    @router.get("/export/{conversation_id}")
    def export_csv(conversation_id: str, request: Request) -> Response:
        orchestrator = request.app.state.orchestrator
        csv_data = orchestrator.export_csv(conversation_id)
        if csv_data is None:
            raise HTTPException(status_code=404, detail="No query result available to export for this session.")
        return Response(
            content=csv_data,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="query-result-{conversation_id}.csv"'},
        )

    @router.get("/schema", response_model=SchemaResponse)
    def get_schema(request: Request, refresh: bool = Query(default=False)) -> SchemaResponse:
        introspector = request.app.state.introspector
        return introspector.get_schema(refresh=refresh)

    @router.get("/definitions", response_model=list[BusinessDefinitionItem])
    def list_definitions(request: Request) -> list[BusinessDefinitionItem]:
        return request.app.state.audit_service.list_definitions()

    @router.put("/definitions/{definition_key}", response_model=BusinessDefinitionItem)
    def update_definition(definition_key: str, patch: BusinessDefinitionUpdate, request: Request) -> BusinessDefinitionItem:
        updated = request.app.state.audit_service.update_definition(definition_key, patch)
        if not updated:
            raise HTTPException(status_code=404, detail="Business definition not found.")
        return updated

    @router.get("/audit")
    def list_audit(request: Request, limit: int = Query(default=40, ge=1, le=200)) -> list[dict[str, Any]]:
        return request.app.state.audit_service.list_audit_logs(limit=limit)

    @router.get("/settings")
    def get_runtime_settings(request: Request) -> dict[str, Any]:
        s = request.app.state.settings
        return {
            "llm_provider": s.llm_provider,
            "app_timezone": s.app_timezone,
            "default_currency": s.default_currency,
            "db_backend": s.db_backend,
            "is_demo_data": s.db_backend == "sqlite",
            "db_max_rows": s.db_max_rows,
            "db_statement_timeout_seconds": s.db_statement_timeout_seconds,
            "approved_schemas": s.approved_schemas,
            "approved_tables": s.approved_tables,
            "sensitive_columns": sorted(s.sensitive_columns),
            "providers": {
                "mock": {"configured": True, "model": "deterministic-local"},
                "gemini": {"configured": s.has_api_key("gemini"), "model": s.gemini_model},
                "openai": {"configured": s.has_api_key("openai"), "model": s.openai_model},
                "groq": {"configured": s.has_api_key("groq"), "model": s.groq_model},
            },
        }

    @router.put("/settings")
    def update_runtime_settings(patch: SettingsUpdateRequest, request: Request) -> dict[str, Any]:
        s = request.app.state.settings
        if patch.llm_provider is not None:
            if patch.llm_provider != "mock" and not s.has_api_key(patch.llm_provider):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot switch to '{patch.llm_provider}' because its API key is not configured in the server environment.",
                )
            s.llm_provider = patch.llm_provider  # type: ignore[assignment]
        if patch.app_timezone is not None:
            s.app_timezone = patch.app_timezone
        if patch.db_max_rows is not None:
            s.db_max_rows = patch.db_max_rows
        if patch.db_statement_timeout_seconds is not None:
            s.db_statement_timeout_seconds = patch.db_statement_timeout_seconds
        return get_runtime_settings(request)

    @router.post("/connection-test")
    def test_connection(request: Request) -> dict[str, Any]:
        return request.app.state.repository.test_connection()

    return router
