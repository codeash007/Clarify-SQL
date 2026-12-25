from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class ConversationState(str, Enum):
    RECEIVED = "RECEIVED"
    ANALYSING = "ANALYSING"
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    READY = "READY"
    GENERATING_SQL = "GENERATING_SQL"
    VALIDATING_SQL = "VALIDATING_SQL"
    EXECUTING = "EXECUTING"
    ANSWERED = "ANSWERED"
    UNSUPPORTED = "UNSUPPORTED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class AmbiguityDimension(str, Enum):
    ENTITY = "entity"
    METRIC = "metric"
    TIME = "time"
    STATUS = "status"
    THRESHOLD = "threshold"
    COMPARISON = "comparison"
    RANKING = "ranking"
    SCOPE = "scope"


class FilterSpec(BaseModel):
    field: str = Field(..., min_length=1, max_length=80)
    operator: Literal["=", "!=", ">", ">=", "<", "<=", "in", "between", "is_null", "is_not_null"] = "="
    value: Any = None
    label: str | None = None


class ClarificationOption(BaseModel):
    id: str
    label: str
    description: str | None = None
    value: str


class IntentExtraction(BaseModel):
    """Structured intent extracted from the user question + clarifications."""

    intent: str = Field(..., min_length=1, max_length=200)
    question_category: str = Field(
        default="general",
        description="Canonical category e.g. order_count, revenue_trend, lost_customers, best_customers, new_customers, payment_status, regional_revenue, unsupported, unsafe",
    )
    entity: str | None = None
    metric: str | None = None
    date_range: str | None = None
    comparison_baseline: str | None = None
    inactivity_days: int | None = Field(default=None, ge=1, le=3650)
    exclude_never_ordered: bool | None = None
    order_status_filter: str | None = None
    payment_status_filter: str | None = None
    region_filter: str | None = None
    filters: list[FilterSpec] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    sort_by: str | None = None
    sort_direction: Literal["asc", "desc"] = "desc"
    limit: int | None = Field(default=None, ge=1, le=100)
    is_unsupported: bool = False
    unsupported_reason: str | None = None
    suggested_alternatives: list[str] = Field(default_factory=list)
    transparency_note: str | None = None
