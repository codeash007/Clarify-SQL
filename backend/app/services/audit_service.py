from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from app.core.config import Settings
from app.core.logging import redact_text
from app.database.connection import open_app_state_db
from app.models.response import BusinessDefinitionItem, BusinessDefinitionUpdate


class AuditAndDefinitionsService:
    """Stores redacted audit history and admin-managed business definitions (PRD FR-15 & FR-16)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def get_definitions_map(self) -> dict[str, dict[str, Any]]:
        items = self.list_definitions()
        return {
            i.definition_key: {
                "display_name": i.display_name,
                "description": i.description,
                "rules_json": i.rules_json,
                "active": i.active,
            }
            for i in items
        }

    def list_definitions(self) -> list[BusinessDefinitionItem]:
        with open_app_state_db(self.settings) as conn:
            rows = conn.execute(
                "SELECT definition_key, display_name, description, rules_json, active FROM business_definitions ORDER BY definition_key"
            ).fetchall()
        return [
            BusinessDefinitionItem(
                definition_key=r["definition_key"],
                display_name=r["display_name"],
                description=r["description"],
                rules_json=json.loads(r["rules_json"] or "{}"),
                active=bool(r["active"]),
            )
            for r in rows
        ]

    def update_definition(self, key: str, patch: BusinessDefinitionUpdate) -> BusinessDefinitionItem | None:
        with open_app_state_db(self.settings) as conn:
            row = conn.execute(
                "SELECT definition_key, display_name, description, rules_json, active FROM business_definitions WHERE definition_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            display_name = patch.display_name if patch.display_name is not None else row["display_name"]
            description = patch.description if patch.description is not None else row["description"]
            rules_json = patch.rules_json if patch.rules_json is not None else json.loads(row["rules_json"] or "{}")
            active = int(patch.active) if patch.active is not None else int(row["active"])
            now_iso = datetime.now(timezone.utc).isoformat()
            conn.execute(
                """
                UPDATE business_definitions
                SET display_name = ?, description = ?, rules_json = ?, active = ?, updated_at = ?
                WHERE definition_key = ?
                """,
                (display_name, description, json.dumps(rules_json), active, now_iso, key),
            )
        return BusinessDefinitionItem(
            definition_key=key,
            display_name=display_name,
            description=description,
            rules_json=rules_json,
            active=bool(active),
        )

    def record_audit(
        self,
        *,
        request_id: str,
        conversation_id: str | None,
        question: str,
        state: str,
        provider_used: str,
        query_plan_json: str | None = None,
        sql_hash: str | None = None,
        row_count: int | None = None,
        execution_ms: float | None = None,
        error_category: str | None = None,
    ) -> None:
        try:
            with open_app_state_db(self.settings) as conn:
                conn.execute(
                    """
                    INSERT INTO audit_logs
                        (request_id, conversation_id, created_at, question, state, provider_used,
                         query_plan_json, sql_hash, row_count, execution_ms, error_category)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        request_id,
                        conversation_id,
                        datetime.now(timezone.utc).isoformat(),
                        redact_text(question)[:500],
                        state,
                        provider_used,
                        redact_text(query_plan_json) if query_plan_json else None,
                        sql_hash,
                        row_count,
                        execution_ms,
                        error_category,
                    ),
                )
        except Exception:
            # Audit write failures must never crash user responses
            pass

    def list_audit_logs(self, limit: int = 50) -> list[dict[str, Any]]:
        safe_limit = max(1, min(limit, 200))
        with open_app_state_db(self.settings) as conn:
            rows = conn.execute(
                """
                SELECT id, request_id, conversation_id, created_at, question, state,
                       provider_used, sql_hash, row_count, execution_ms, error_category
                FROM audit_logs ORDER BY id DESC LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [dict(r) for r in rows]
