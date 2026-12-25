from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.core.config import Settings
from app.database.connection import ensure_local_databases, open_readonly_sqlite


def _tmp_settings(tmp_path: Path) -> Settings:
    return Settings(
        database_url="",
        database_sqlite_path=str(tmp_path / "demo.sqlite"),
        audit_sqlite_path=str(tmp_path / "state.sqlite"),
    )


def test_readonly_sqlite_blocks_direct_writes(tmp_path: Path):
    cfg = _tmp_settings(tmp_path)
    ensure_local_databases(cfg)

    with open_readonly_sqlite(cfg, apply_authorizer=True) as conn:
        for stmt in [
            "DELETE FROM orders",
            "UPDATE customers SET region = 'Mars'",
            "INSERT INTO customers (customer_id, customer_name, email, created_at, region, status) VALUES (999,'x','x@x.com','2026-01-01','North','active')",
            "DROP TABLE orders",
            "CREATE TABLE hack (a INT)",
        ]:
            with pytest.raises((sqlite3.DatabaseError, sqlite3.OperationalError)):
                conn.execute(stmt)


def test_readonly_authorizer_blocks_sensitive_email_and_pragma(tmp_path: Path):
    cfg = _tmp_settings(tmp_path)
    ensure_local_databases(cfg)

    with open_readonly_sqlite(cfg, apply_authorizer=True) as conn:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("SELECT email FROM customers LIMIT 1").fetchall()
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("SELECT * FROM sqlite_master").fetchall()
        # Non-sensitive columns work fine
        rows = conn.execute("SELECT customer_id, customer_name FROM customers LIMIT 3").fetchall()
        assert len(rows) == 3
