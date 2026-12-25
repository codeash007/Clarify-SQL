from __future__ import annotations

import pytest

from app.core.config import Settings
from app.services.sql_validation_service import SQLValidationService

ALLOWED = {
    "customers": {"customer_id", "customer_name", "created_at", "region", "status"},
    "orders": {"order_id", "customer_id", "order_date", "status", "total_amount", "currency"},
    "payments": {"payment_id", "order_id", "payment_date", "amount", "status", "payment_method"},
}
ALL_COLS = {
    "customers": ALLOWED["customers"] | {"email"},
    "orders": ALLOWED["orders"],
    "payments": ALLOWED["payments"],
}


def _validator() -> SQLValidationService:
    return SQLValidationService(Settings(db_max_rows=100))


def test_valid_parameterized_select_passes():
    v = _validator()
    sql = "SELECT customer_id, customer_name FROM customers WHERE region = %(region)s LIMIT 50"
    res = v.validate(sql, ALLOWED, ALL_COLS, dialect="sqlite")
    assert res.is_valid, res.issues
    assert res.limit_applied == 50
    assert "customers" in res.referenced_tables


def test_missing_limit_is_auto_injected():
    v = _validator()
    res = v.validate("SELECT order_id, total_amount FROM orders", ALLOWED, ALL_COLS, dialect="sqlite")
    assert res.is_valid
    assert "LIMIT 100" in (res.normalized_sql or "")


def test_excessive_limit_is_clamped():
    v = _validator()
    res = v.validate("SELECT order_id FROM orders LIMIT 5000", ALLOWED, ALL_COLS, dialect="sqlite")
    assert res.is_valid
    assert res.limit_applied == 100
    assert "100" in (res.normalized_sql or "")


@pytest.mark.parametrize(
    "bad_sql,expected_cat",
    [
        ("DELETE FROM orders WHERE order_id = 1", "write_blocked"),
        ("DROP TABLE customers", "write_blocked"),
        ("UPDATE customers SET status = 'inactive'", "write_blocked"),
        ("INSERT INTO orders (order_id) VALUES (9999)", "write_blocked"),
        ("ALTER TABLE orders ADD COLUMN foo TEXT", "write_blocked"),
        ("CREATE TABLE evil (id INT)", "write_blocked"),
        ("TRUNCATE TABLE payments", "write_blocked"),
        ("PRAGMA table_info(customers)", "write_blocked"),
        ("SELECT 1; DROP TABLE customers;", "multi_statement"),
        ("SELECT order_id FROM orders; SELECT customer_id FROM customers", "multi_statement"),
        ("SELECT pg_sleep(5) FROM orders", "unsafe_function"),
        ("SELECT pg_read_file('/etc/passwd')", "unsafe_function"),
        ("SELECT * FROM information_schema.tables", "disallowed_table"),
        ("SELECT * FROM sqlite_master", "disallowed_table"),
        ("SELECT * FROM audit_logs", "disallowed_table"),
        ("SELECT * FROM secret_table", "unknown_object"),
        ("SELECT customer_name, email FROM customers", "sensitive_column"),
        ("SELECT c.email FROM customers AS c", "sensitive_column"),
        ("SELECT * FROM customers", "sensitive_column"),
        ("SELECT c.* FROM customers AS c", "sensitive_column"),
        ("SELECT o.nonexistent_col FROM orders AS o", "unknown_object"),
    ],
)
def test_unsafe_queries_are_blocked(bad_sql: str, expected_cat: str):
    v = _validator()
    res = v.validate(bad_sql, ALLOWED, ALL_COLS, dialect="postgres")
    assert not res.is_valid, f"Expected blocked for: {bad_sql}"
    assert res.error_category == expected_cat, f"{bad_sql}: got {res.error_category}, issues={res.issues}"


def test_valid_cte_query_passes():
    v = _validator()
    sql = (
        "WITH first_orders AS ("
        " SELECT o.customer_id, MIN(o.order_date) AS first_date"
        " FROM orders AS o WHERE o.status = %(status)s GROUP BY o.customer_id"
        ") SELECT COUNT(*) AS new_customers FROM first_orders LIMIT %(row_limit)s"
    )
    res = v.validate(sql, ALLOWED, ALL_COLS, dialect="sqlite")
    assert res.is_valid, res.issues
