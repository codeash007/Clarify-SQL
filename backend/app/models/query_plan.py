from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.models.intent import FilterSpec


class DateBounds(BaseModel):
    label: str
    start_iso: str | None = None
    end_iso: str | None = None
    timezone: str = "UTC"
    policy: str = "calendar_month"


class ConfidenceChecklist(BaseModel):
    """Explicit reliability checks (PRD Section 7.6). Never uses LLM self-reported %."""

    required_fields_resolved: bool = False
    schema_references_grounded: bool = False
    business_definitions_known: bool = False
    sql_validation_passed: bool = False
    result_plausible: bool = False


class QueryPlan(BaseModel):
    """Typed, validated intermediate representation passed into SQL generation."""

    question_category: str
    original_question: str
    resolved_summary: str
    entity: str
    metric: str
    definition_key: str | None = None
    definition_name: str | None = None
    date_bounds: DateBounds
    inactivity_days: int | None = Field(default=None, ge=1, le=3650)
    exclude_never_ordered: bool | None = None
    order_status_filter: str | None = "completed"
    payment_status_filter: str | None = None
    region_filter: str | None = None
    filters: list[FilterSpec] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    sort_by: str | None = None
    sort_direction: Literal["asc", "desc"] = "desc"
    limit: int = Field(default=100, ge=1, le=100)
    tables_needed: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class GeneratedSQL(BaseModel):
    sql: str = Field(..., min_length=1, max_length=10000)
    params: dict[str, Any] = Field(default_factory=dict)
    explanation: str = ""
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_columns: list[str] = Field(default_factory=list)


class ValidationResult(BaseModel):
    is_valid: bool
    normalized_sql: str | None = None
    referenced_tables: list[str] = Field(default_factory=list)
    referenced_columns: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    error_category: str | None = None
    limit_applied: int | None = None
