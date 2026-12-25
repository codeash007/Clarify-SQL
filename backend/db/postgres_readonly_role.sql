-- ============================================================
-- Dedicated Read-Only PostgreSQL Role (PRD Section 8.2 & 12.1)
-- Run as DB administrator / superuser. Change password before use!
-- ============================================================

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'analytics_ro') THEN
        CREATE ROLE analytics_ro LOGIN PASSWORD 'change_me_readonly_password';
    END IF;
END $$;

-- Enforce read-only transactions and bounded execution at the role level
ALTER ROLE analytics_ro SET default_transaction_read_only = on;
ALTER ROLE analytics_ro SET statement_timeout = '10s';
ALTER ROLE analytics_ro SET lock_timeout = '2s';
ALTER ROLE analytics_ro SET idle_in_transaction_session_timeout = '15s';

-- Restrict database/schema privileges
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO analytics_ro;

-- Column-level restriction: omit sensitive PII column customers.email
GRANT SELECT (customer_id, customer_name, created_at, region, status)
    ON TABLE public.customers TO analytics_ro;

GRANT SELECT ON TABLE public.orders TO analytics_ro;
GRANT SELECT ON TABLE public.payments TO analytics_ro;
GRANT SELECT ON TABLE public.business_definitions TO analytics_ro;

-- Explicitly revoke any write privileges
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER
    ON ALL TABLES IN SCHEMA public FROM analytics_ro;
