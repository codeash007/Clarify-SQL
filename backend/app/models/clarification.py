from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.models.intent import AmbiguityDimension, ClarificationOption, FilterSpec


class ClarificationDecision(BaseModel):
    """Structured output contract for the Clarification Engine (PRD Section 7.5)."""

    status: Literal["ready", "needs_clarification", "unsupported"]
    intent: str = Field(..., min_length=1, max_length=200)
    entity: str | None = None
    metric: str | None = None
    date_range: str | None = None
    filters: list[FilterSpec] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    sort_by: str | None = None
    limit: int | None = Field(default=None, ge=1, le=100)
    missing_information: list[str] = Field(default_factory=list)
    ambiguity_dimensions: list[AmbiguityDimension] = Field(default_factory=list)
    question_to_user: str | None = None
    options: list[ClarificationOption] = Field(default_factory=list)
    default_option_label: str | None = None
    summary_if_confirmed: str | None = None
    unsupported_reason: str | None = None
    suggested_alternatives: list[str] = Field(default_factory=list)
    transparency_note: str | None = None
