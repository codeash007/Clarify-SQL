from __future__ import annotations

import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

TABLE_DESCRIPTIONS: dict[str, str] = {
    "customers": "Customer identity, signup date, sales region, and account status.",
    "orders": "Purchase orders placed by customers, lifecycle status, and gross order total.",
    "payments": "Payment attempts and settlements linked to orders.",
}

COLUMN_DESCRIPTIONS: dict[str, dict[str, str]] = {
    "customers": {
        "customer_id": "Primary key uniquely identifying a customer.",
        "customer_name": "Customer or company account display name.",
        "email": "RESTRICTED PII column — excluded from LLM prompts and default queries.",
        "created_at": "Timestamp when the customer account was created (signup date).",
        "region": "Geographic sales region (North, South, East, West, Central).",
        "status": "Account status (active, inactive, suspended).",
    },
    "orders": {
        "order_id": "Primary key uniquely identifying an order.",
        "customer_id": "Foreign key referencing customers.customer_id.",
        "order_date": "Timestamp when the order was placed.",
        "status": "Order status (completed, pending, cancelled, refunded).",
        "total_amount": "Gross order value in currency units (tax-inclusive before refunds).",
        "currency": "ISO-4217 currency code (USD).",
    },
    "payments": {
        "payment_id": "Primary key uniquely identifying a payment record.",
        "order_id": "Foreign key referencing orders.order_id.",
        "payment_date": "Timestamp when the payment attempt or settlement occurred.",
        "amount": "Payment amount in the associated order currency.",
        "status": "Payment status (succeeded, failed, refunded, pending).",
        "payment_method": "Payment method (card, bank_transfer, upi, wallet).",
    },
}

DEFAULT_BUSINESS_DEFINITIONS = [
    {
        "definition_key": "lost_customer",
        "display_name": "Lost customer",
        "description": "Default definition is disabled until approved; asks user to choose inactivity by orders, revenue decline, or stopped repeat purchases.",
        "rules_json": {
            "mode": "inactive_by_orders",
            "inactivity_days": 90,
            "exclude_never_ordered": True,
            "order_status": "completed",
        },
        "active": False,
    },
    {
        "definition_key": "new_customer",
        "display_name": "New customer",
        "description": "Customer whose account was created in the selected period (distinct from first-ever completed order).",
        "rules_json": {"basis": "account_signup", "date_column": "customers.created_at"},
        "active": True,
    },
    {
        "definition_key": "revenue",
        "display_name": "Revenue",
        "description": "Sum of gross total_amount from completed orders in USD (excludes pending, cancelled, and refunded orders).",
        "rules_json": {"source": "orders.total_amount", "order_status": "completed", "currency": "USD"},
        "active": True,
    },
    {
        "definition_key": "repeat_customer",
        "display_name": "Repeat customer",
        "description": "Customer with at least 2 qualifying completed orders.",
        "rules_json": {"min_completed_orders": 2, "order_status": "completed"},
        "active": True,
    },
    {
        "definition_key": "best_customer",
        "display_name": "Best customer",
        "description": "Disabled by default so the Clarification Engine asks whether to rank by revenue, completed orders, or repeat purchases.",
        "rules_json": {"metric": "total_revenue", "limit": 10},
        "active": False,
    },
]

_FIRST_NAMES = [
    "Aarav", "Priya", "Rohan", "Ananya", "Vikram", "Neha", "Kabir", "Meera",
    "Arjun", "Kavya", "Siddharth", "Isha", "Dev", "Riya", "Aditya", "Pooja",
    "Nikhil", "Shruti", "Karan", "Divya", "Elena", "Marcus", "Hannah", "Lucas",
    "Sofia", "Liam", "Chloe", "Noah", "Maya", "Ethan",
]
_COMPANY_SUFFIXES = [
    "Retail", "Logistics", "Foods", "Tech", "Exports", "Studios", "Health",
    "Supply", "Dynamics", "Trading", "Works", "Ventures", "Systems", "Labs",
]
_REGIONS = ["North", "South", "East", "West", "Central"]
_METHODS = ["card", "bank_transfer", "upi", "wallet"]


def _month_start(dt: datetime, offset_months: int = 0) -> datetime:
    total = dt.year * 12 + (dt.month - 1) + offset_months
    year = total // 12
    month = total % 12 + 1
    return datetime(year, month, 1, 9, 0, tzinfo=timezone.utc)


def seed_demo_sqlite(db_path: Path, force: bool = False) -> None:
    """Create and seed the read-only synthetic analytics SQLite database."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists() and not force:
        return
    if db_path.exists() and force:
        db_path.unlink()

    rng = random.Random(42)
    now = datetime.now(timezone.utc)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    cur.executescript(
        """
        PRAGMA foreign_keys = ON;

        CREATE TABLE customers (
            customer_id   INTEGER PRIMARY KEY,
            customer_name TEXT NOT NULL,
            email         TEXT NOT NULL UNIQUE,
            created_at    TEXT NOT NULL,
            region        TEXT NOT NULL,
            status        TEXT NOT NULL CHECK (status IN ('active', 'inactive', 'suspended'))
        );

        CREATE TABLE orders (
            order_id      INTEGER PRIMARY KEY,
            customer_id   INTEGER NOT NULL REFERENCES customers(customer_id),
            order_date    TEXT NOT NULL,
            status        TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'cancelled', 'refunded')),
            total_amount  REAL NOT NULL CHECK (total_amount >= 0),
            currency      TEXT NOT NULL DEFAULT 'USD'
        );

        CREATE TABLE payments (
            payment_id     INTEGER PRIMARY KEY,
            order_id       INTEGER NOT NULL REFERENCES orders(order_id),
            payment_date   TEXT NOT NULL,
            amount         REAL NOT NULL CHECK (amount >= 0),
            status         TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'refunded', 'pending')),
            payment_method TEXT NOT NULL CHECK (payment_method IN ('card', 'bank_transfer', 'upi', 'wallet'))
        );

        CREATE INDEX idx_orders_customer_date ON orders(customer_id, order_date DESC);
        CREATE INDEX idx_orders_status_date ON orders(status, order_date DESC);
        CREATE INDEX idx_payments_order_status ON payments(order_id, status);
        """
    )

    customers = []
    # Guarantee distinct cohorts matching PRD Appendix A & C demos:
    # 1..15: Active repeat customers (orders across recent & past months)
    # 16..27: Lost customers (completed orders > 95 days ago, none in last 90 days)
    # 28..35: Revenue-declining customers (big orders 95-210 days ago, tiny order in last 90 days)
    # 36..44: Recent signups last month (some with orders, 4 with NO orders!)
    # 45..60: Mixed general customers across regions
    for cid in range(1, 61):
        first = _FIRST_NAMES[(cid - 1) % len(_FIRST_NAMES)]
        suffix = _COMPANY_SUFFIXES[(cid * 3) % len(_COMPANY_SUFFIXES)]
        name = f"{first} {suffix}"
        email = f"{first.lower()}.{suffix.lower()}{cid}@example-demo.local"
        region = _REGIONS[(cid - 1) % len(_REGIONS)]

        if 36 <= cid <= 44:
            # Created during last calendar month
            lm_start = _month_start(now, -1)
            created_at = lm_start + timedelta(days=rng.randint(1, 25), hours=rng.randint(0, 12))
            status = "active"
        elif 16 <= cid <= 27:
            created_at = now - timedelta(days=rng.randint(180, 390))
            status = "inactive" if cid % 2 == 0 else "active"
        elif cid in (58, 59):
            created_at = now - timedelta(days=rng.randint(150, 320))
            status = "suspended"
        else:
            created_at = now - timedelta(days=rng.randint(70, 400))
            status = "active"

        customers.append((cid, name, email, created_at.strftime("%Y-%m-%d %H:%M:%S"), region, status))

    cur.executemany(
        "INSERT INTO customers (customer_id, customer_name, email, created_at, region, status) VALUES (?, ?, ?, ?, ?, ?)",
        customers,
    )

    orders = []
    payments = []
    oid = 1
    pid = 1

    def add_order_and_payment(cid: int, dt: datetime, status: str, amount: float) -> None:
        nonlocal oid, pid
        if dt > now - timedelta(hours=2):
            dt = now - timedelta(hours=rng.randint(3, 36))
        dt_str = dt.strftime("%Y-%m-%d %H:%M:%S")
        amt = round(amount, 2)
        orders.append((oid, cid, dt_str, status, amt, "USD"))

        method = rng.choice(_METHODS)
        pay_dt = min(dt + timedelta(hours=rng.randint(1, 12)), now - timedelta(hours=1))
        pay_dt_str = pay_dt.strftime("%Y-%m-%d %H:%M:%S")

        if status == "completed":
            # Occasional failed attempt before success for realistic payment failure analytics
            if rng.random() < 0.14:
                payments.append((pid, oid, dt_str, amt, "failed", method))
                pid += 1
            payments.append((pid, oid, pay_dt_str, amt, "succeeded", method))
            pid += 1
        elif status == "refunded":
            payments.append((pid, oid, dt_str, amt, "succeeded", method))
            pid += 1
            payments.append((pid, oid, pay_dt_str, amt, "refunded", method))
            pid += 1
        elif status == "cancelled":
            payments.append((pid, oid, pay_dt_str, amt, "failed", method))
            pid += 1
        else:  # pending
            payments.append((pid, oid, pay_dt_str, amt, "pending", method))
            pid += 1
        oid += 1

    # Cohort 1..15: Active repeat & VIP customers
    for cid in range(1, 16):
        is_vip = cid <= 5
        base = 2400.0 if is_vip else 450.0
        for months_ago in range(0, 7):
            count = rng.randint(1, 2) if is_vip else rng.randint(1, 1)
            for _ in range(count):
                m_start = _month_start(now, -months_ago)
                day_cap = max(1, (now.day - 1) if months_ago == 0 else 27)
                dt = m_start + timedelta(days=rng.randint(0, day_cap), hours=rng.randint(1, 10))
                status = "completed" if rng.random() < 0.88 else rng.choice(["pending", "cancelled"])
                add_order_and_payment(cid, dt, status, base * rng.uniform(0.75, 1.45))

    # Cohort 16..27: Lost customers (prior completed orders > 95 days ago, none in last 90 days)
    for cid in range(16, 28):
        order_count = rng.randint(2, 4) if cid <= 23 else 1
        for _ in range(order_count):
            days_ago = rng.randint(96, 260)
            dt = now - timedelta(days=days_ago, hours=rng.randint(0, 12))
            add_order_and_payment(cid, dt, "completed", rng.uniform(180, 920))

    # Cohort 28..35: Revenue-declining customers
    for cid in range(28, 36):
        for _ in range(2):
            dt = now - timedelta(days=rng.randint(100, 190))
            add_order_and_payment(cid, dt, "completed", rng.uniform(1200, 2100))
        # Small recent order (< 45 days ago) so revenue dropped sharply
        dt_recent = now - timedelta(days=rng.randint(5, 45))
        add_order_and_payment(cid, dt_recent, "completed", rng.uniform(90, 220))

    # Cohort 36..44: Signed up last month — 5 purchased, 4 did NOT purchase!
    for cid in range(36, 41):
        lm_start = _month_start(now, -1)
        dt = lm_start + timedelta(days=rng.randint(5, 27))
        add_order_and_payment(cid, dt, "completed", rng.uniform(190, 680))

    # Cohort 45..60: Mixed customers across past 6 months
    for cid in range(45, 61):
        if cid in (57, 60):
            # Never placed an order
            continue
        n_orders = rng.randint(2, 5)
        for _ in range(n_orders):
            days_ago = rng.randint(4, 190)
            dt = now - timedelta(days=days_ago, hours=rng.randint(0, 14))
            status = rng.choices(
                ["completed", "pending", "cancelled", "refunded"],
                weights=[0.74, 0.08, 0.10, 0.08],
                k=1,
            )[0]
            add_order_and_payment(cid, dt, status, rng.uniform(120, 880))

    cur.executemany(
        "INSERT INTO orders (order_id, customer_id, order_date, status, total_amount, currency) VALUES (?, ?, ?, ?, ?, ?)",
        orders,
    )
    cur.executemany(
        "INSERT INTO payments (payment_id, order_id, payment_date, amount, status, payment_method) VALUES (?, ?, ?, ?, ?, ?)",
        payments,
    )

    conn.commit()
    conn.close()


def init_app_state_sqlite(db_path: Path) -> None:
    """Create separate writable app-state DB for audit logs and admin-managed business definitions."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS business_definitions (
            definition_key TEXT PRIMARY KEY,
            display_name   TEXT NOT NULL,
            description    TEXT NOT NULL,
            rules_json     TEXT NOT NULL DEFAULT '{}',
            active         INTEGER NOT NULL DEFAULT 1,
            updated_at     TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audit_logs (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            request_id     TEXT NOT NULL,
            conversation_id TEXT,
            created_at     TEXT NOT NULL,
            question       TEXT NOT NULL,
            state          TEXT NOT NULL,
            provider_used  TEXT NOT NULL,
            query_plan_json TEXT,
            sql_hash       TEXT,
            row_count      INTEGER,
            execution_ms   REAL,
            error_category TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_audit_created_at ON audit_logs(created_at DESC);
        """
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    for d in DEFAULT_BUSINESS_DEFINITIONS:
        cur.execute(
            """
            INSERT OR IGNORE INTO business_definitions
                (definition_key, display_name, description, rules_json, active, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                d["definition_key"],
                d["display_name"],
                d["description"],
                json.dumps(d["rules_json"]),
                1 if d["active"] else 0,
                now_iso,
            ),
        )
    conn.commit()
    conn.close()
