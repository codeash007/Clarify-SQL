from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx

from app.core.config import BACKEND_DIR
from app.models.intent import IntentExtraction
from app.models.query_plan import GeneratedSQL, QueryPlan
from app.providers.base import LLMProvider, ProviderError

PROMPTS_DIR = BACKEND_DIR / "prompts"


def _load_prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, re.DOTALL)
    if m:
        cleaned = m.group(1)
    return json.loads(cleaned)


class BaseHTTPJSONProvider(LLMProvider):
    """Shared prompt formatting and safe JSON parsing for hosted LLM APIs."""

    timeout_seconds: int = 20
    max_prompt_chars: int = 16000

    async def _complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise NotImplementedError

    def _bound(self, text: str) -> str:
        return text[: self.max_prompt_chars]

    async def extract_intent(
        self,
        question: str,
        clarification_history: list[dict[str, str]],
        schema_context: str,
        definitions: dict[str, dict[str, Any]],
        current_date: str,
        timezone_name: str,
    ) -> IntentExtraction:
        sys_prompt = _load_prompt("intent_prompt.txt").format(
            schema_context=schema_context,
            definitions_context=json.dumps(definitions, indent=2),
            current_date=current_date,
            timezone=timezone_name,
        )
        user_payload = json.dumps(
            {
                "question": question,
                "clarification_history": clarification_history,
                "output_schema": IntentExtraction.model_json_schema(),
            },
            indent=2,
        )
        raw = await self._complete_json(self._bound(sys_prompt), self._bound(user_payload))
        return IntentExtraction.model_validate(raw)

    async def generate_sql(
        self,
        plan: QueryPlan,
        schema_context: str,
        dialect: str,
        max_rows: int,
        validation_feedback: str | None = None,
    ) -> GeneratedSQL:
        sys_prompt = _load_prompt("sql_prompt.txt").format(
            schema_context=schema_context,
            dialect=dialect,
            max_rows=max_rows,
            validation_feedback=validation_feedback or "None",
        )
        user_payload = json.dumps(
            {
                "query_plan": plan.model_dump(),
                "output_schema": GeneratedSQL.model_json_schema(),
            },
            indent=2,
        )
        raw = await self._complete_json(self._bound(sys_prompt), self._bound(user_payload))
        return GeneratedSQL.model_validate(raw)

    async def summarize_result(
        self,
        plan: QueryPlan,
        columns: list[str],
        rows: list[dict[str, Any]],
        row_count: int,
        truncated: bool,
    ) -> tuple[str, str]:
        sys_prompt = _load_prompt("answer_prompt.txt")
        user_payload = json.dumps(
            {
                "question": plan.original_question,
                "resolved_summary": plan.resolved_summary,
                "period": plan.date_bounds.label,
                "columns": columns,
                "rows_sample": rows[:25],
                "row_count": row_count,
                "truncated": truncated,
            },
            indent=2,
        )
        raw = await self._complete_json(self._bound(sys_prompt), self._bound(user_payload))
        return str(raw.get("headline", "Query completed")), str(raw.get("summary", ""))


class GeminiProvider(BaseHTTPJSONProvider):
    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", timeout_seconds: int = 20, max_prompt_chars: int = 16000) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_prompt_chars = max_prompt_chars

    async def _complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderError("GEMINI_API_KEY is not configured.", self.name)
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(url, params={"key": self.api_key}, json=body)
                resp.raise_for_status()
                data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return _extract_json(text)
        except Exception as exc:
            raise ProviderError("Gemini provider request failed or returned invalid JSON.", self.name) from exc


class OpenAICompatibleProvider(BaseHTTPJSONProvider):
    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: int = 20,
        max_prompt_chars: int = 16000,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.max_prompt_chars = max_prompt_chars

    async def _complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderError(f"API key for {self.name} is not configured.", self.name)
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        body = {
            "model": self.model,
            "temperature": 0.0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                resp = await client.post(url, headers=headers, json=body)
                resp.raise_for_status()
                data = resp.json()
            text = data["choices"][0]["message"]["content"]
            return _extract_json(text)
        except Exception as exc:
            raise ProviderError(f"{self.name} provider request failed or returned invalid JSON.", self.name) from exc
