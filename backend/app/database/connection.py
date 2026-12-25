from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from typing import Iterator

from app.core.config import Settings
from app.database.seed_demo import init_app_state_sqlite, seed_demo_sqlite

_ALLOWED_SQLITE_ACTIONS = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
}


def _make_sqlite_authorizer(approved_tables: set[str], sensitive_cols: set[str]):
    """Defense-in-depth SQLite authorizer blocking writes, ATTACH, PRAGMAs, and PII columns."""

    def authorizer(action_code: int, arg1: str | None, arg2: str | None, dbname: str | None, trigger: str | None) -> int:
        if action_code == sqlite3.SQLITE_READ:
            tbl = (arg1 or "").lower()
            col = (arg2 or "").lower()
            # Virtual CTE / subquery tables have dbname=None; real tables always belong to 'main'
            if dbname is None:
                return sqlite3.SQLITE_OK
            if dbname.lower() != "main":
                return sqlite3.SQLITE_DENY
            if tbl and tbl not in approved_tables:
                return sqlite3.SQLITE_DENY
            if f"{tbl}.{col}" in sensitive_cols:
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        if action_code in _ALLOWED_SQLITE_ACTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    return authorizer


def ensure_local_databases(settings: Settings) -> None:
    if settings.db_backend == "sqlite":
        seed_demo_sqlite(settings.resolved_sqlite_path, force=False)
    init_app_state_sqlite(settings.resolved_audit_sqlite_path)


@contextmanager
def open_readonly_sqlite(settings: Settings, apply_authorizer: bool = True) -> Iterator[sqlite3.Connection]:
    """Open demo analytics SQLite DB strictly read-only with timeout & optional authorizer."""
    db_path = settings.resolved_sqlite_path
    seed_demo_sqlite(db_path, force=False)
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=float(settings.db_statement_timeout_seconds))
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only = ON;")
        deadline = time.monotonic() + float(settings.db_statement_timeout_seconds)

        def _timeout_handler() -> int:
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(_timeout_handler, 5000)

        if apply_authorizer:
            approved = {t.lower() for t in settings.approved_tables}
            conn.set_authorizer(_make_sqlite_authorizer(approved, settings.sensitive_columns))
        yield conn
    finally:
        conn.close()


@contextmanager
def open_readonly_postgres(settings: Settings):
    """Open a PostgreSQL connection enforced to read-only transaction with statement timeout."""
    try:
        import psycopg  # type: ignore
        from psycopg.rows import dict_row  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL driver (psycopg) is not installed. Run: pip install \"psycopg[binary]>=3.2.0\""
        ) from exc

    timeout_ms = int(settings.db_statement_timeout_seconds * 1000)
    conn = psycopg.connect(
        settings.database_url,
        row_factory=dict_row,
        connect_timeout=min(10, settings.db_statement_timeout_seconds),
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION READ ONLY")
            cur.execute(f"SET LOCAL statement_timeout = {timeout_ms}")
        yield conn
    finally:
        try:
            conn.rollback()
        finally:
            conn.close()


@contextmanager
def open_app_state_db(settings: Settings) -> Iterator[sqlite3.Connection]:
    init_app_state_sqlite(settings.resolved_audit_sqlite_path)
    conn = sqlite3.connect(str(settings.resolved_audit_sqlite_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
