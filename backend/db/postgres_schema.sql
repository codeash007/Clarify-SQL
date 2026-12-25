-- ============================================================
-- Company Analytics Schema (PostgreSQL 16+)
-- Synthetic / MVP logical model matching PRD Section 9.
-- ============================================================

CREATE TABLE IF NOT EXISTS customers (
    customer_id     INTEGER PRIMARY KEY,
    customer_name   TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE, -- RESTRICTED / sensitive by default
    created_at      TIMESTAMPTZ NOT NULL,
    region          TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('active', 'inactive', 'suspended'))
);

COMMENT ON TABLE customers IS 'Customer identity, signup date, region and account status.';
COMMENT ON COLUMN customers.customer_id IS 'Primary key identifying each customer.';
COMMENT ON COLUMN customers.customer_name IS 'Display name of the customer or account.';
COMMENT ON COLUMN customers.email IS 'RESTRICTED PII column; blocked from prompts and default queries.';
COMMENT ON COLUMN customers.created_at IS 'Timestamp when the customer account was created (signup date).';
COMMENT ON COLUMN customers.region IS 'Geographic sales region: North, South, East, West, Central.';
COMMENT ON COLUMN customers.status IS 'Account status: active, inactive, or suspended.';

CREATE TABLE IF NOT EXISTS orders (
    order_id        INTEGER PRIMARY KEY,
    customer_id     INTEGER NOT NULL REFERENCES customers(customer_id),
    order_date      TIMESTAMPTZ NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'cancelled', 'refunded')),
    total_amount    NUMERIC(12, 2) NOT NULL CHECK (total_amount >= 0),
    currency        TEXT NOT NULL DEFAULT 'USD'
);

COMMENT ON TABLE orders IS 'Purchase order events, lifecycle status and gross order amount.';
COMMENT ON COLUMN orders.order_id IS 'Primary key identifying each order.';
COMMENT ON COLUMN orders.customer_id IS 'Foreign key referencing customers.customer_id.';
COMMENT ON COLUMN orders.order_date IS 'Timestamp when the order was placed.';
COMMENT ON COLUMN orders.status IS 'Order lifecycle status: completed, pending, cancelled, refunded.';
COMMENT ON COLUMN orders.total_amount IS 'Gross order amount in currency units (tax-inclusive before refunds).';
COMMENT ON COLUMN orders.currency IS 'ISO-4217 currency code (e.g., USD).';

CREATE TABLE IF NOT EXISTS payments (
    payment_id      INTEGER PRIMARY KEY,
    order_id        INTEGER NOT NULL REFERENCES orders(order_id),
    payment_date    TIMESTAMPTZ NOT NULL,
    amount          NUMERIC(12, 2) NOT NULL CHECK (amount >= 0),
    status          TEXT NOT NULL CHECK (status IN ('succeeded', 'failed', 'refunded', 'pending')),
    payment_method  TEXT NOT NULL CHECK (payment_method IN ('card', 'bank_transfer', 'upi', 'wallet'))
);

COMMENT ON TABLE payments IS 'Payment attempts and settlements associated with orders.';
COMMENT ON COLUMN payments.payment_id IS 'Primary key identifying each payment record.';
COMMENT ON COLUMN payments.order_id IS 'Foreign key referencing orders.order_id.';
COMMENT ON COLUMN payments.payment_date IS 'Timestamp when the payment attempt or settlement occurred.';
COMMENT ON COLUMN payments.amount IS 'Payment amount in the associated order currency.';
COMMENT ON COLUMN payments.status IS 'Payment status: succeeded, failed, refunded, pending.';
COMMENT ON COLUMN payments.payment_method IS 'Payment rail used: card, bank_transfer, upi, wallet.';

CREATE TABLE IF NOT EXISTS business_definitions (
    definition_key  TEXT PRIMARY KEY,
    display_name    TEXT NOT NULL,
    description     TEXT NOT NULL,
    rules_json      JSONB NOT NULL DEFAULT '{}'::jsonb,
    active          BOOLEAN NOT NULL DEFAULT TRUE
);

COMMENT ON TABLE business_definitions IS 'Admin-managed business metric and term definitions (PRD FR-15).';

CREATE INDEX IF NOT EXISTS idx_orders_customer_date ON orders(customer_id, order_date DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status_date ON orders(status, order_date DESC);
CREATE INDEX IF NOT EXISTS idx_payments_order_status ON payments(order_id, status);
CREATE INDEX IF NOT EXISTS idx_customers_created_at ON customers(created_at);
