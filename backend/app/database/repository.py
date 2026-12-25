from __future__ import annotations

import re
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.config import Settings
from app.database.connection import open_readonly_postgres, open_readonly_sqlite

_PG_PARAM_RE = re.compile(r"%\(([a-zA-Z_][a-zA-Z0-9_]*)\)s")


class QueryExecutionError(Exception):
    def __init__(self, category: str, user_message: str) -> None:
        super().__init__(user_message)
        self.category = category
        self.user_message = user_message


@dataclass
class ExecutionResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    row_count: int
    execution_ms: float
    truncated: bool


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def convert_pg_params_to_sqlite(sql: str) -> str:
    """Convert %(name)s parameter placeholders to SQLite :name placeholders."""
    return _PG_PARAM_RE.sub(r":\1", sql)


class ReadOnlyRepository:
    """Executes validated, parameterized read-only SQL queries with row caps and timeouts."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def test_connection(self) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            if self.settings.db_backend == "postgres":
                with open_readonly_postgres(self.settings) as conn:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1 AS ok")
                        cur.fetchone()
            else:
                with open_readonly_sqlite(self.settings, apply_authorizer=True) as conn:
                    conn.execute("SELECT 1 AS ok").fetchone()
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            return {"ok": True, "backend": self.settings.db_backend, "latency_ms": elapsed}
        except Exception as exc:
            return {"ok": False, "backend": self.settings.db_backend, "error": self._classify_error(exc)[1]}

    def execute_query(self, sql: str, params: dict[str, Any], max_rows: int | None = None) -> ExecutionResult:
        cap = min(max_rows or self.settings.db_max_rows, self.settings.db_max_rows)
        started = time.perf_counter()

        try:
            if self.settings.db_backend == "postgres":
                return self._exec_postgres(sql, params, cap, started)
            return self._exec_sqlite(sql, params, cap, started)
        except QueryExecutionError:
            raise
        except Exception as exc:
            cat, msg = self._classify_error(exc)
            raise QueryExecutionError(cat, msg) from exc

    def _exec_sqlite(self, sql: str, params: dict[str, Any], cap: int, started: float) -> ExecutionResult:
        sqlite_sql = convert_pg_params_to_sqlite(sql)
        with open_readonly_sqlite(self.settings, apply_authorizer=True) as conn:
            cur = conn.execute(sqlite_sql, params or {})
            raw_rows = cur.fetchmany(cap + 1)
            columns = [d[0] for d in cur.description] if cur.description else []
            truncated = len(raw_rows) > cap
            rows = [
                {col: _json_safe(row[idx]) for idx, col in enumerate(columns)}
                for row in raw_rows[:cap]
            ]
            elapsed = round((time.perf_counter() - started) * 1000, 2)
            return ExecutionResult(
                columns=columns,
                rows=rows,
                row_count=len(rows),
                execution_ms=elapsed,
                truncated=truncated,
            )

    def _exec_postgres(self, sql: str, params: dict[str, Any], cap: int, started: float) -> ExecutionResult:
        with open_readonly_postgres(self.settings) as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or {})
                raw_rows = cur.fetchmany(cap + 1)
                columns = [d.name for d in cur.description] if cur.description else []
                truncated = len(raw_rows) > cap
                rows = [
                    {col: _json_safe(r[col]) for col in columns}
                    for r in raw_rows[:cap]
                ]
                elapsed = round((time.perf_counter() - started) * 1000, 2)
                return ExecutionResult(
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    execution_ms=elapsed,
                    truncated=truncated,
                )

    @staticmethod
    def _classify_error(exc: Exception) -> tuple[str, str]:
        msg_lower = str(exc).lower()
        if isinstance(exc, sqlite3.OperationalError) and "interrupted" in msg_lower:
            return "timeout", "Query exceeded the configured statement timeout. Try narrowing the date range or adding a filter."
        if "timeout" in msg_lower or "statement_timeout" in msg_lower or "canceling statement" in msg_lower:
            return "timeout", "Query exceeded the configured statement timeout. Try narrowing the date range or scope."
        if "not authorized" in msg_lower or "readonly" in msg_lower or "permission denied" in msg_lower:
            return "permission_denied", "The read-only database account cannot perform that operation or access the requested column."
        if "no such table" in msg_lower or "no such column" in msg_lower or "does not exist" in msg_lower:
            return "unknown_object", "One or more requested tables or columns are not available in the approved schema."
        return "execution_failed", "The query could not be executed safely against the connected database."
