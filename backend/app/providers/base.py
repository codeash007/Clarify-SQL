from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from app.models.intent import IntentExtraction
from app.models.query_plan import GeneratedSQL, QueryPlan


class ProviderError(Exception):
    """Raised when an LLM provider is unavailable, misconfigured, or returns invalid output."""

    def __init__(self, message: str, provider: str) -> None:
        super().__init__(message)
        self.provider = provider
        self.user_message = message


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    async def extract_intent(
        self,
        question: str,
        clarification_history: list[dict[str, str]],
        schema_context: str,
        definitions: dict[str, dict[str, Any]],
        current_date: str,
        timezone_name: str,
    ) -> IntentExtraction:
        """Extract structured intent from user question and clarification turns."""

    @abstractmethod
    async def generate_sql(
        self,
        plan: QueryPlan,
        schema_context: str,
        dialect: str,
        max_rows: int,
        validation_feedback: str | None = None,
    ) -> GeneratedSQL:
        """Generate a single parameterized read-only SQL query from a validated QueryPlan."""

    @abstractmethod
    async def summarize_result(
        self,
        plan: QueryPlan,
        columns: list[str],
        rows: list[dict[str, Any]],
        row_count: int,
        truncated: bool,
    ) -> tuple[str, str]:
        """Return (headline, summary) grounded exclusively in the executed result rows."""
