from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.models.clarification import ClarificationDecision
from app.models.intent import ConversationState
from app.models.query_plan import ConfidenceChecklist, QueryPlan


class AskRequest(BaseModel):
    question: str = Field(..., max_length=1000)
    conversation_id: str | None = None
    mode: str = Field(default="clarify_first", pattern="^(clarify_first|direct)$")


class ClarifyRequest(BaseModel):
    conversation_id: str
    answer: str = Field(..., max_length=500)
    option_id: str | None = None
    use_default: bool = False


class StateTransition(BaseModel):
    state: ConversationState
    label: str
    detail: str | None = None


class ClarificationPromptPayload(BaseModel):
    question: str
    options: list[dict[str, Any]] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    ambiguity_dimensions: list[str] = Field(default_factory=list)
    default_option_label: str | None = None
    allow_custom: bool = True


class QueryResultPayload(BaseModel):
    headline: str
    summary: str
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    execution_ms: float
    sql: str
    sql_hash: str
    params: dict[str, Any] = Field(default_factory=dict)
    tables_used: list[str] = Field(default_factory=list)
    period_label: str
    applied_filters: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    metric_definition: str | None = None
    truncated: bool = False
    is_demo_data: bool = True
    chart_hint: dict[str, Any] | None = None


class TurnResponse(BaseModel):
    request_id: str
    conversation_id: str
    state: ConversationState
    original_question: str
    resolved_interpretation: str | None = None
    state_history: list[StateTransition] = Field(default_factory=list)
    clarification: ClarificationPromptPayload | None = None
    clarification_decision: ClarificationDecision | None = None
    query_plan: QueryPlan | None = None
    result: QueryResultPayload | None = None
    error_message: str | None = None
    error_category: str | None = None
    suggested_alternatives: list[str] = Field(default_factory=list)
    confidence_checklist: ConfidenceChecklist = Field(default_factory=ConfidenceChecklist)
    provider_used: str = "mock"
    db_backend: str = "sqlite"
    regenerated_once: bool = False


class ColumnMeta(BaseModel):
    name: str
    data_type: str
    description: str = ""
    is_primary_key: bool = False
    is_foreign_key: bool = False
    references: str | None = None
    sensitive: bool = False
    sample_values: list[str] = Field(default_factory=list)


class TableMeta(BaseModel):
    name: str
    schema_name: str = "public"
    description: str = ""
    row_count: int | None = None
    columns: list[ColumnMeta] = Field(default_factory=list)


class SchemaResponse(BaseModel):
    db_backend: str
    is_demo_data: bool
    approved_schemas: list[str]
    tables: list[TableMeta]
    relationships: list[str]
    last_refreshed_at: str


class BusinessDefinitionItem(BaseModel):
    definition_key: str
    display_name: str
    description: str
    rules_json: dict[str, Any] = Field(default_factory=dict)
    active: bool = True


class BusinessDefinitionUpdate(BaseModel):
    display_name: str | None = None
    description: str | None = None
    rules_json: dict[str, Any] | None = None
    active: bool | None = None


class SettingsUpdateRequest(BaseModel):
    llm_provider: str | None = Field(default=None, pattern="^(mock|gemini|openai|groq)$")
    app_timezone: str | None = None
    db_max_rows: int | None = Field(default=None, ge=1, le=1000)
    db_statement_timeout_seconds: int | None = Field(default=None, ge=1, le=60)
