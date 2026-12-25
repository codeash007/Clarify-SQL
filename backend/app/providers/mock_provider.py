from __future__ import annotations

import re
from typing import Any

from app.models.intent import FilterSpec, IntentExtraction
from app.models.query_plan import GeneratedSQL, QueryPlan
from app.providers.base import LLMProvider
from app.services.date_policy import cutoff_iso

_DAYS_RE = re.compile(r"\b(\d{1,3})\s*(?:day|days)\b", re.IGNORECASE)
_TOP_N_RE = re.compile(r"\b(?:top|best|highest|first)\s+(\d{1,3})\b", re.IGNORECASE)
_REGIONS = ("north", "south", "east", "west", "central")
_ORDER_STATUSES = ("completed", "pending", "cancelled", "refunded")
_PAYMENT_STATUSES = ("succeeded", "failed", "refunded", "pending")


def _extract_region(text: str) -> str | None:
    lower = text.lower()
    for r in _REGIONS:
        if re.search(rf"\b{r}\b", lower):
            return r.capitalize()
    return None


def _extract_date_range(text: str) -> str | None:
    lower = text.lower()
    if re.search(r"\blast\s+(?:six|6)\s+months?\b|\bpast\s+(?:six|6)\s+months?\b", lower):
        return "last_6_months"
    if re.search(r"\blast\s+(?:12|twelve)\s+months?\b|\bpast\s+year\b|\blast\s+year\b", lower):
        return "last_12_months"
    if re.search(r"\blast\s+month\b|\bprevious\s+month\b", lower):
        return "last_month"
    if re.search(r"\bthis\s+month\b|\bcurrent\s+month\b", lower):
        return "this_month"
    if re.search(r"\bthis\s+quarter\b|\bcurrent\s+quarter\b", lower):
        return "this_quarter"
    if re.search(r"\blast\s+quarter\b|\bprevious\s+quarter\b", lower):
        return "last_quarter"
    if re.search(r"\bthis\s+year\b|\byt[d]\b|\bcurrent\s+year\b", lower):
        return "this_year"
    if re.search(r"\ball[\s-]?(?:time|available\s+history|history)\b", lower):
        return "all_time"
    m = _DAYS_RE.search(lower)
    if m:
        return f"last_{m.group(1)}_days"
    return None


def _month_expr(column: str, dialect: str) -> str:
    if dialect == "postgres":
        return f"TO_CHAR(DATE_TRUNC('month', {column}), 'YYYY-MM')"
    return f"strftime('%Y-%m', {column})"


class MockLLMProvider(LLMProvider):
    """Deterministic zero-cost local provider for interactive demos, offline dev, and automated tests."""

    name = "mock"

    async def extract_intent(
        self,
        question: str,
        clarification_history: list[dict[str, str]],
        schema_context: str,
        definitions: dict[str, dict[str, Any]],
        current_date: str,
        timezone_name: str,
    ) -> IntentExtraction:
        q_lower = question.lower().strip()
        answers_text = " ".join(turn.get("answer", "") for turn in clarification_history).lower()
        combined = f"{q_lower} {answers_text}".strip()

        # 1. Unsupported / predictive / out-of-scope checks
        unsupported_triggers = [
            ("predict", "churn", "forecast", "likely to leave", "most likely", "next month's sales", "will buy"),
            ("email", "phone number", "address", "credit card", "ssn", "password"),
            ("support ticket", "employee", "salary", "inventory", "warehouse", "product catalog", "marketing campaign", "weather", "stock price"),
        ]
        if any(k in q_lower for k in ("likely to leave", "churn prediction", "predict", "forecast", "will churn", "next quarter projection")):
            return IntentExtraction(
                intent="Predictive churn or forecast query",
                question_category="unsupported",
                is_unsupported=True,
                unsupported_reason=(
                    "The current database and MVP do not include an approved churn prediction or forecasting model. "
                    "I can show customers who meet a defined inactivity rule or historical trend, which is factual rather than predictive."
                ),
                suggested_alternatives=[
                    "Show customers with no completed orders in the last 90 days.",
                    "Compare monthly order count for the last six months.",
                    "Show customers whose revenue declined compared with an earlier period.",
                ],
            )

        if any(k in q_lower for k in ("email", "e-mail", "contact email")):
            return IntentExtraction(
                intent="Request restricted customer email field",
                question_category="unsupported",
                is_unsupported=True,
                unsupported_reason=(
                    "The column customers.email is marked as restricted/sensitive PII and is blocked from prompts and query results by policy."
                ),
                suggested_alternatives=[
                    "Show customer names and regions instead of email addresses.",
                    "Which 10 customers generated the highest revenue this quarter?",
                ],
            )

        if any(k in q_lower for k in unsupported_triggers[2]):
            return IntentExtraction(
                intent="Out-of-scope domain entity",
                question_category="unsupported",
                is_unsupported=True,
                unsupported_reason=(
                    "The requested data is not available in the approved company analytics schema "
                    "(only customers, orders, and payments are connected)."
                ),
                suggested_alternatives=[
                    "How many orders were placed last month?",
                    "Show payment success and failure counts by month.",
                    "Group monthly revenue by region for this year.",
                ],
            )

        region = _extract_region(combined)
        date_range = _extract_date_range(combined)
        days_match = _DAYS_RE.search(combined)
        inactivity_days = int(days_match.group(1)) if days_match else None
        top_match = _TOP_N_RE.search(combined)
        limit = int(top_match.group(1)) if top_match else None

        # Order status detection
        order_status: str | None = None
        for st in _ORDER_STATUSES:
            if re.search(rf"\b{st}\b", combined):
                order_status = st
                break
        if "exclude cancelled" in answers_text or "completed only" in answers_text or "only completed" in answers_text:
            order_status = "completed"
        elif "all orders" in answers_text or "include all" in answers_text:
            order_status = "all"

        # 2. Lost / inactive / churned customers (PRD central example!)
        if any(p in q_lower for p in ("lost customer", "churned customer", "inactive customer", "no completed order", "no order in", "haven't ordered", "stopped ordering", "dormant customer")):
            metric: str | None = None
            if any(p in combined for p in ("no completed order", "no order", "inactive by order", "inactivity", "haven't ordered", "dormant")):
                metric = "inactive_by_orders"
            elif any(p in combined for p in ("revenue decline", "revenue has declined", "declin", "fallen", "drop")):
                metric = "declining_revenue"
            elif any(p in combined for p in ("repeat", "stopped repeat")):
                metric = "stopped_repeat"

            # Check whether user answered whether to exclude never-ordered customers
            exclude_never: bool | None = None
            if any(p in combined for p in ("exclude them", "exclude never", "prior purchase", "previously ordered", "at least one", "yes, exclude", "only prior")):
                exclude_never = True
            elif any(p in combined for p in ("include never", "include everyone", "even never", "all registered")):
                exclude_never = False
            elif "no completed order" in q_lower and inactivity_days:
                # Direct explicit prompt like starter prompt: "Show customers with no completed orders in the last 90 days."
                exclude_never = True

            # Check active business definition if user hasn't specified metric
            lost_def = definitions.get("lost_customer", {})
            if lost_def.get("active") and not metric:
                rules = lost_def.get("rules_json", {})
                metric = rules.get("mode", "inactive_by_orders")
                if inactivity_days is None:
                    inactivity_days = rules.get("inactivity_days", 90)
                if exclude_never is None:
                    exclude_never = rules.get("exclude_never_ordered", True)

            if metric == "inactive_by_orders" and "no order" in combined and order_status is None:
                order_status = "completed"

            return IntentExtraction(
                intent="Identify lost or inactive customers",
                question_category="lost_customers",
                entity="customers",
                metric=metric,
                date_range=date_range or (f"last_{inactivity_days}_days" if inactivity_days else None),
                inactivity_days=inactivity_days,
                exclude_never_ordered=exclude_never,
                order_status_filter=order_status or ("completed" if metric else None),
                region_filter=region,
                limit=limit or 100,
                sort_by="last_order_date",
                sort_direction="asc",
            )

        # 3. Best / top customers
        if any(p in q_lower for p in ("best customer", "top customer", "most valuable customer", "highest value customer", "highest revenue", "most orders")):
            metric = None
            if any(p in combined for p in ("revenue", "spend", "spent", "sales", "value", "amount")):
                metric = "total_revenue"
            elif any(p in combined for p in ("number of order", "order count", "most order", "orders count")):
                metric = "order_count"
            elif any(p in combined for p in ("repeat", "repeat-purchase", "repeat purchase")):
                metric = "repeat_orders"
            elif any(p in combined for p in ("average order", "aov")):
                metric = "avg_order_value"

            best_def = definitions.get("best_customer", {})
            if best_def.get("active") and not metric:
                rules = best_def.get("rules_json", {})
                metric = rules.get("metric", "total_revenue")
                limit = limit or rules.get("limit", 10)

            return IntentExtraction(
                intent="Rank top customers by chosen performance metric",
                question_category="best_customers",
                entity="customers",
                metric=metric,
                date_range=date_range,
                order_status_filter=order_status or "completed",
                region_filter=region,
                group_by=["customer_id", "customer_name"],
                sort_by=metric,
                sort_direction="desc",
                limit=limit or (10 if metric else None),
            )

        # 4. New customers / signups vs first purchase (PRD Appendix A3)
        if any(p in q_lower for p in ("new customer", "signed up", "sign up", "signup", "first order", "first purchase")):
            metric = "account_signups"
            transparency = None
            if any(p in combined for p in ("first order", "first-ever order", "first purchase", "first paid")):
                metric = "first_purchase_customers"
            else:
                transparency = (
                    "Counting accounts created during the selected period. "
                    "Note: customers who made their first-ever purchase in this period is a separate metric."
                )
            return IntentExtraction(
                intent="Count new customers for the specified period",
                question_category="new_customers",
                entity="customers",
                metric=metric,
                date_range=date_range or "last_month",
                order_status_filter="completed" if metric == "first_purchase_customers" else None,
                region_filter=region,
                transparency_note=transparency,
            )

        # 5. Repeat customers
        if "repeat customer" in q_lower or "more than once" in q_lower or "returning customer" in q_lower:
            return IntentExtraction(
                intent="List repeat customers with at least 2 completed orders",
                question_category="repeat_customers",
                entity="customers",
                metric="repeat_customers",
                date_range=date_range or "all_time",
                order_status_filter="completed",
                region_filter=region,
                group_by=["customer_id", "customer_name"],
                sort_by="order_count",
                sort_direction="desc",
                limit=limit or 50,
            )

        # 6. Payment success & failure counts / payment methods
        if "payment" in q_lower:
            if "method" in q_lower or "card" in q_lower or "upi" in q_lower or "bank" in q_lower or "wallet" in q_lower:
                return IntentExtraction(
                    intent="Summarize payments grouped by payment method and status",
                    question_category="payment_by_method",
                    entity="payments",
                    metric="payment_count_and_amount",
                    date_range=date_range or "all_time",
                    group_by=["payment_method", "status"],
                    sort_by="payment_count",
                    sort_direction="desc",
                    limit=50,
                )
            p_status = None
            for st in _PAYMENT_STATUSES:
                if st in combined:
                    p_status = st
                    break
            group_by = ["month"] if ("month" in q_lower or "trend" in q_lower or "success and failure" in q_lower) else ["status"]
            return IntentExtraction(
                intent="Analyze payment status counts over time",
                question_category="payment_status_by_month" if "month" in group_by else "payment_status_summary",
                entity="payments",
                metric="payment_count",
                date_range=date_range or ("last_6_months" if "month" in group_by else "all_time"),
                payment_status_filter=None if ("success and failure" in q_lower or "by status" in q_lower) else p_status,
                group_by=group_by,
                sort_by="month" if "month" in group_by else "payment_count",
                sort_direction="asc" if "month" in group_by else "desc",
                limit=50,
            )

        # 7. Revenue dropped / comparison without baseline
        if any(p in q_lower for p in ("revenue drop", "revenue fall", "revenue decline", "sales drop")) and "customer" not in q_lower:
            baseline = None
            if any(p in combined for p in ("previous month", "last month", "month over month", "prior month")):
                baseline = "previous_month"
            elif any(p in combined for p in ("same month last year", "year over year", "last year")):
                baseline = "same_month_last_year"
            elif any(p in combined for p in ("last quarter", "previous quarter")):
                baseline = "previous_quarter"
            return IntentExtraction(
                intent="Compare revenue against an earlier baseline period",
                question_category="revenue_trend",
                entity="orders",
                metric="total_revenue",
                date_range=date_range or "last_6_months",
                comparison_baseline=baseline,
                order_status_filter="completed",
                group_by=["month"],
                sort_by="month",
                sort_direction="asc",
                limit=24,
            )

        # 8. Regional revenue / orders
        if "region" in q_lower:
            if "month" in q_lower:
                return IntentExtraction(
                    intent="Group monthly revenue by sales region",
                    question_category="regional_monthly_revenue",
                    entity="orders",
                    metric="total_revenue",
                    date_range=date_range or "this_year",
                    order_status_filter="completed",
                    region_filter=region,
                    group_by=["month", "region"],
                    sort_by="month",
                    sort_direction="asc",
                    limit=100,
                )
            return IntentExtraction(
                intent="Summarize revenue and order count by sales region",
                question_category="regional_revenue",
                entity="orders",
                metric="total_revenue",
                date_range=date_range or "all_time",
                order_status_filter=order_status or "completed",
                region_filter=region,
                group_by=["region"],
                sort_by="total_revenue",
                sort_direction="desc",
                limit=20,
            )

        # 9. Monthly order count / revenue trend
        if any(p in q_lower for p in ("monthly order", "orders by month", "order count for the last", "compare monthly order", "orders per month", "order trend")):
            return IntentExtraction(
                intent="Compare monthly order count over time",
                question_category="monthly_order_count",
                entity="orders",
                metric="order_count",
                date_range=date_range or "last_6_months",
                order_status_filter=order_status or "completed",
                region_filter=region,
                group_by=["month"],
                sort_by="month",
                sort_direction="asc",
                limit=24,
            )

        if any(p in q_lower for p in ("monthly revenue", "revenue by month", "revenue trend", "sales trend", "sales by month")):
            return IntentExtraction(
                intent="Compare monthly revenue over time",
                question_category="revenue_trend",
                entity="orders",
                metric="total_revenue",
                date_range=date_range or "last_6_months",
                order_status_filter=order_status or "completed",
                region_filter=region,
                group_by=["month"],
                sort_by="month",
                sort_direction="asc",
                limit=24,
            )

        # 10. Average order value
        if any(p in q_lower for p in ("average order", "aov", "avg order")):
            return IntentExtraction(
                intent="Calculate average order value",
                question_category="avg_order_value",
                entity="orders",
                metric="avg_order_value",
                date_range=date_range or "all_time",
                order_status_filter=order_status or "completed",
                region_filter=region,
            )

        # 11. Total revenue / sales
        if any(p in q_lower for p in ("revenue", "total sales", "how much did we sell", "how much money", "total amount")):
            return IntentExtraction(
                intent="Calculate total revenue from qualifying orders",
                question_category="total_revenue",
                entity="orders",
                metric="total_revenue",
                date_range=date_range,
                order_status_filter=order_status or "completed",
                region_filter=region,
            )

        # 12. Order count / orders placed
        if any(p in q_lower for p in ("order", "orders", "purchase", "purchases")):
            if "by status" in q_lower or "status breakdown" in q_lower:
                return IntentExtraction(
                    intent="Count orders grouped by status",
                    question_category="order_status_breakdown",
                    entity="orders",
                    metric="order_count",
                    date_range=date_range or "all_time",
                    order_status_filter="all",
                    group_by=["status"],
                    sort_by="order_count",
                    sort_direction="desc",
                    limit=20,
                )
            return IntentExtraction(
                intent="Count orders placed during the specified period",
                question_category="order_count",
                entity="orders",
                metric="order_count",
                date_range=date_range,
                order_status_filter=order_status or "completed",
                region_filter=region,
            )

        # 13. General customer count / list
        if "customer" in q_lower:
            if any(p in q_lower for p in ("how many", "count", "total")):
                return IntentExtraction(
                    intent="Count customers",
                    question_category="customer_count",
                    entity="customers",
                    metric="customer_count",
                    date_range=date_range or "all_time",
                    region_filter=region,
                    group_by=["region"] if "region" in q_lower else [],
                )
            return IntentExtraction(
                intent="List customers with summary metrics",
                question_category="best_customers",
                entity="customers",
                metric="total_revenue" if "top" in q_lower else None,
                date_range=date_range,
                order_status_filter="completed",
                region_filter=region,
                limit=limit or 20,
            )

        # Fallback: unsupported rather than silently hallucinating
        return IntentExtraction(
            intent="Unrecognized analytical request",
            question_category="unsupported",
            is_unsupported=True,
            unsupported_reason=(
                "I could not map that question confidently to a supported analytical pattern over customers, orders, or payments "
                "(tip: try configuring Gemini, OpenAI, or Groq in Settings for open-ended questions)."
            ),
            suggested_alternatives=[
                "How many orders were placed last month?",
                "Show me our lost customers.",
                "Who are our best customers?",
                "Compare monthly order count for the last six months.",
                "Show payment success and failure counts by month.",
            ],
        )

    async def generate_sql(
        self,
        plan: QueryPlan,
        schema_context: str,
        dialect: str,
        max_rows: int,
        validation_feedback: str | None = None,
    ) -> GeneratedSQL:
        limit = min(plan.limit, max_rows)
        cat = plan.question_category
        params: dict[str, Any] = {"row_limit": limit}
        start_iso = plan.date_bounds.start_iso
        end_iso = plan.date_bounds.end_iso
        month_o = _month_expr("o.order_date", dialect)
        month_p = _month_expr("p.payment_date", dialect)

        def order_date_clause(alias: str = "o") -> str:
            clauses = []
            if start_iso:
                clauses.append(f"{alias}.order_date >= %(start_date)s")
                params["start_date"] = start_iso
            if end_iso:
                clauses.append(f"{alias}.order_date < %(end_date)s")
                params["end_date"] = end_iso
            return " AND ".join(clauses)

        if cat == "lost_customers":
            days = plan.inactivity_days or 90
            params["cutoff_date"] = cutoff_iso(days, plan.date_bounds.timezone, dialect)
            params["completed_status"] = plan.order_status_filter or "completed"

            if plan.metric == "declining_revenue":
                params["recent_cutoff"] = cutoff_iso(days, plan.date_bounds.timezone, dialect)
                params["prior_start"] = cutoff_iso(days * 2, plan.date_bounds.timezone, dialect)
                sql = (
                    "WITH period_rev AS ("
                    " SELECT c.customer_id, c.customer_name, c.region,"
                    " SUM(CASE WHEN o.order_date >= %(prior_start)s AND o.order_date < %(recent_cutoff)s THEN o.total_amount ELSE 0 END) AS prior_revenue,"
                    " SUM(CASE WHEN o.order_date >= %(recent_cutoff)s THEN o.total_amount ELSE 0 END) AS recent_revenue"
                    " FROM customers AS c"
                    " JOIN orders AS o ON o.customer_id = c.customer_id AND o.status = %(completed_status)s"
                    " GROUP BY c.customer_id, c.customer_name, c.region"
                    ")"
                    " SELECT customer_id, customer_name, region, ROUND(prior_revenue, 2) AS prior_revenue,"
                    " ROUND(recent_revenue, 2) AS recent_revenue,"
                    " ROUND(prior_revenue - recent_revenue, 2) AS revenue_drop"
                    " FROM period_rev"
                    " WHERE prior_revenue > 0 AND recent_revenue < prior_revenue"
                    " ORDER BY revenue_drop DESC LIMIT %(row_limit)s"
                )
                return GeneratedSQL(
                    sql=sql,
                    params=params,
                    explanation="Customers whose completed-order revenue in the recent window fell below the preceding window.",
                    referenced_tables=["customers", "orders"],
                    referenced_columns=["customer_id", "customer_name", "region", "order_date", "status", "total_amount"],
                )

            if plan.metric == "stopped_repeat":
                sql = (
                    "SELECT c.customer_id, c.customer_name, c.region,"
                    " COUNT(o.order_id) AS prior_completed_orders,"
                    " MAX(o.order_date) AS last_order_date"
                    " FROM customers AS c"
                    " JOIN orders AS o ON o.customer_id = c.customer_id AND o.status = %(completed_status)s"
                    " GROUP BY c.customer_id, c.customer_name, c.region"
                    " HAVING COUNT(o.order_id) >= 2 AND MAX(o.order_date) < %(cutoff_date)s"
                    " ORDER BY last_order_date ASC LIMIT %(row_limit)s"
                )
                return GeneratedSQL(
                    sql=sql,
                    params=params,
                    explanation=f"Repeat customers (2+ completed orders) with no completed order in the last {days} days.",
                    referenced_tables=["customers", "orders"],
                    referenced_columns=["customer_id", "customer_name", "region", "order_id", "order_date", "status"],
                )

            # Default: inactive_by_orders
            exclude_never = True if plan.exclude_never_ordered is None else plan.exclude_never_ordered
            if exclude_never:
                having_sql = "HAVING COUNT(o.order_id) > 0 AND MAX(o.order_date) < %(cutoff_date)s"
            else:
                having_sql = "HAVING MAX(o.order_date) IS NULL OR MAX(o.order_date) < %(cutoff_date)s"
            null_order = "ORDER BY last_order_date ASC" if dialect == "sqlite" else "ORDER BY last_order_date ASC NULLS FIRST"
            sql = (
                "SELECT c.customer_id, c.customer_name, c.region,"
                " COUNT(o.order_id) AS completed_orders,"
                " MAX(o.order_date) AS last_order_date"
                " FROM customers AS c"
                " LEFT JOIN orders AS o ON o.customer_id = c.customer_id AND o.status = %(completed_status)s"
                " GROUP BY c.customer_id, c.customer_name, c.region"
                f" {having_sql} {null_order} LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation=(
                    f"Customers with no completed orders in the last {days} days"
                    + (" (excluding customers who never placed an order)." if exclude_never else " (including accounts with zero orders).")
                ),
                referenced_tables=["customers", "orders"],
                referenced_columns=["customer_id", "customer_name", "region", "order_id", "order_date", "status"],
            )

        if cat == "best_customers":
            where_parts = []
            if plan.order_status_filter and plan.order_status_filter != "all":
                where_parts.append("o.status = %(order_status)s")
                params["order_status"] = plan.order_status_filter
            dc = order_date_clause("o")
            if dc:
                where_parts.append(dc)
            if plan.region_filter:
                where_parts.append("c.region = %(region)s")
                params["region"] = plan.region_filter
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""

            if plan.metric == "order_count":
                order_col = "order_count"
            elif plan.metric == "avg_order_value":
                order_col = "avg_order_value"
            elif plan.metric == "repeat_orders":
                order_col = "order_count"
            else:
                order_col = "total_revenue"
            having_sql = "HAVING COUNT(o.order_id) >= 2" if plan.metric == "repeat_orders" else ""
            sql = (
                "SELECT c.customer_id, c.customer_name, c.region,"
                " COUNT(o.order_id) AS order_count,"
                " ROUND(SUM(o.total_amount), 2) AS total_revenue,"
                " ROUND(AVG(o.total_amount), 2) AS avg_order_value"
                " FROM customers AS c"
                " JOIN orders AS o ON o.customer_id = c.customer_id"
                f" {where_sql}"
                " GROUP BY c.customer_id, c.customer_name, c.region"
                f" {having_sql}"
                f" ORDER BY {order_col} DESC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation=f"Top customers ranked by {order_col}.",
                referenced_tables=["customers", "orders"],
                referenced_columns=["customer_id", "customer_name", "region", "order_id", "order_date", "status", "total_amount"],
            )

        if cat == "new_customers":
            if plan.metric == "first_purchase_customers":
                params["completed_status"] = "completed"
                having_parts = []
                if start_iso:
                    having_parts.append("MIN(o.order_date) >= %(start_date)s")
                    params["start_date"] = start_iso
                if end_iso:
                    having_parts.append("MIN(o.order_date) < %(end_date)s")
                    params["end_date"] = end_iso
                having_sql = f"HAVING {' AND '.join(having_parts)}" if having_parts else ""
                sql = (
                    "WITH first_orders AS ("
                    " SELECT o.customer_id, MIN(o.order_date) AS first_order_date"
                    " FROM orders AS o WHERE o.status = %(completed_status)s"
                    " GROUP BY o.customer_id"
                    f" {having_sql}"
                    ")"
                    " SELECT COUNT(*) AS new_customers FROM first_orders LIMIT %(row_limit)s"
                )
                return GeneratedSQL(
                    sql=sql,
                    params=params,
                    explanation="Count of customers whose first-ever completed order occurred during the period.",
                    referenced_tables=["orders"],
                    referenced_columns=["customer_id", "order_date", "status"],
                )
            where_parts = []
            if start_iso:
                where_parts.append("c.created_at >= %(start_date)s")
                params["start_date"] = start_iso
            if end_iso:
                where_parts.append("c.created_at < %(end_date)s")
                params["end_date"] = end_iso
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = (
                "SELECT COUNT(*) AS new_customers"
                f" FROM customers AS c {where_sql} LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Count of customer accounts created during the period.",
                referenced_tables=["customers"],
                referenced_columns=["created_at"],
            )

        if cat == "repeat_customers":
            params["completed_status"] = "completed"
            sql = (
                "SELECT c.customer_id, c.customer_name, c.region,"
                " COUNT(o.order_id) AS completed_orders,"
                " ROUND(SUM(o.total_amount), 2) AS total_revenue"
                " FROM customers AS c"
                " JOIN orders AS o ON o.customer_id = c.customer_id AND o.status = %(completed_status)s"
                " GROUP BY c.customer_id, c.customer_name, c.region"
                " HAVING COUNT(o.order_id) >= 2"
                " ORDER BY completed_orders DESC, total_revenue DESC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Customers with at least 2 completed orders.",
                referenced_tables=["customers", "orders"],
                referenced_columns=["customer_id", "customer_name", "region", "order_id", "status", "total_amount"],
            )

        if cat == "payment_status_by_month":
            where_parts = []
            if start_iso:
                where_parts.append("p.payment_date >= %(start_date)s")
                params["start_date"] = start_iso
            if end_iso:
                where_parts.append("p.payment_date < %(end_date)s")
                params["end_date"] = end_iso
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = (
                f"SELECT {month_p} AS month,"
                " SUM(CASE WHEN p.status = 'succeeded' THEN 1 ELSE 0 END) AS succeeded_count,"
                " SUM(CASE WHEN p.status = 'failed' THEN 1 ELSE 0 END) AS failed_count,"
                " SUM(CASE WHEN p.status = 'refunded' THEN 1 ELSE 0 END) AS refunded_count,"
                " SUM(CASE WHEN p.status = 'pending' THEN 1 ELSE 0 END) AS pending_count,"
                " ROUND(SUM(CASE WHEN p.status = 'succeeded' THEN p.amount ELSE 0 END), 2) AS succeeded_amount"
                f" FROM payments AS p {where_sql}"
                " GROUP BY month ORDER BY month ASC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Monthly breakdown of succeeded, failed, refunded, and pending payments.",
                referenced_tables=["payments"],
                referenced_columns=["payment_date", "status", "amount"],
            )

        if cat == "payment_status_summary":
            where_parts = []
            if plan.payment_status_filter:
                where_parts.append("p.status = %(payment_status)s")
                params["payment_status"] = plan.payment_status_filter
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = (
                "SELECT p.status, COUNT(*) AS payment_count,"
                " ROUND(SUM(p.amount), 2) AS total_amount"
                f" FROM payments AS p {where_sql}"
                " GROUP BY p.status ORDER BY payment_count DESC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Count and total amount of payments grouped by status.",
                referenced_tables=["payments"],
                referenced_columns=["status", "amount"],
            )

        if cat == "payment_by_method":
            sql = (
                "SELECT p.payment_method, p.status, COUNT(*) AS payment_count,"
                " ROUND(SUM(p.amount), 2) AS total_amount"
                " FROM payments AS p"
                " GROUP BY p.payment_method, p.status"
                " ORDER BY payment_count DESC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Payment counts and amounts grouped by payment method and status.",
                referenced_tables=["payments"],
                referenced_columns=["payment_method", "status", "amount"],
            )

        if cat in ("monthly_order_count", "revenue_trend"):
            where_parts = []
            if plan.order_status_filter and plan.order_status_filter != "all":
                where_parts.append("o.status = %(order_status)s")
                params["order_status"] = plan.order_status_filter
            dc = order_date_clause("o")
            if dc:
                where_parts.append(dc)
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = (
                f"SELECT {month_o} AS month,"
                " COUNT(o.order_id) AS order_count,"
                " ROUND(SUM(o.total_amount), 2) AS total_revenue"
                f" FROM orders AS o {where_sql}"
                " GROUP BY month ORDER BY month ASC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Monthly order counts and gross revenue trend.",
                referenced_tables=["orders"],
                referenced_columns=["order_id", "order_date", "status", "total_amount"],
            )

        if cat in ("regional_revenue", "regional_monthly_revenue"):
            where_parts = []
            if plan.order_status_filter and plan.order_status_filter != "all":
                where_parts.append("o.status = %(order_status)s")
                params["order_status"] = plan.order_status_filter
            dc = order_date_clause("o")
            if dc:
                where_parts.append(dc)
            if plan.region_filter:
                where_parts.append("c.region = %(region)s")
                params["region"] = plan.region_filter
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            if cat == "regional_monthly_revenue":
                sql = (
                    f"SELECT {month_o} AS month, c.region,"
                    " COUNT(o.order_id) AS order_count,"
                    " ROUND(SUM(o.total_amount), 2) AS total_revenue"
                    " FROM orders AS o JOIN customers AS c ON c.customer_id = o.customer_id"
                    f" {where_sql}"
                    " GROUP BY month, c.region ORDER BY month ASC, total_revenue DESC LIMIT %(row_limit)s"
                )
            else:
                sql = (
                    "SELECT c.region, COUNT(o.order_id) AS order_count,"
                    " ROUND(SUM(o.total_amount), 2) AS total_revenue"
                    " FROM orders AS o JOIN customers AS c ON c.customer_id = o.customer_id"
                    f" {where_sql}"
                    " GROUP BY c.region ORDER BY total_revenue DESC LIMIT %(row_limit)s"
                )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Order count and revenue grouped by customer region.",
                referenced_tables=["orders", "customers"],
                referenced_columns=["order_id", "customer_id", "order_date", "status", "total_amount", "region"],
            )

        if cat == "order_status_breakdown":
            dc = order_date_clause("o")
            where_sql = f"WHERE {dc}" if dc else ""
            sql = (
                "SELECT o.status, COUNT(*) AS order_count,"
                " ROUND(SUM(o.total_amount), 2) AS total_amount"
                f" FROM orders AS o {where_sql}"
                " GROUP BY o.status ORDER BY order_count DESC LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Breakdown of orders by status.",
                referenced_tables=["orders"],
                referenced_columns=["status", "total_amount", "order_date"],
            )

        if cat == "avg_order_value":
            where_parts = []
            if plan.order_status_filter and plan.order_status_filter != "all":
                where_parts.append("o.status = %(order_status)s")
                params["order_status"] = plan.order_status_filter
            dc = order_date_clause("o")
            if dc:
                where_parts.append(dc)
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = (
                "SELECT COUNT(*) AS order_count,"
                " ROUND(AVG(o.total_amount), 2) AS avg_order_value,"
                " ROUND(SUM(o.total_amount), 2) AS total_revenue"
                f" FROM orders AS o {where_sql} LIMIT %(row_limit)s"
            )
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Average order value for qualifying orders.",
                referenced_tables=["orders"],
                referenced_columns=["total_amount", "status", "order_date"],
            )

        if cat == "customer_count":
            where_parts = []
            if plan.region_filter:
                where_parts.append("c.region = %(region)s")
                params["region"] = plan.region_filter
            where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            sql = f"SELECT COUNT(*) AS customer_count FROM customers AS c {where_sql} LIMIT %(row_limit)s"
            return GeneratedSQL(
                sql=sql,
                params=params,
                explanation="Total number of customers matching filters.",
                referenced_tables=["customers"],
                referenced_columns=["customer_id", "region"],
            )

        # Default: order_count / total_revenue
        where_parts = []
        if plan.order_status_filter and plan.order_status_filter != "all":
            where_parts.append("o.status = %(order_status)s")
            params["order_status"] = plan.order_status_filter
        dc = order_date_clause("o")
        if dc:
            where_parts.append(dc)
        if plan.region_filter:
            where_parts.append("c.region = %(region)s")
            params["region"] = plan.region_filter
        where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
        join_sql = "JOIN customers AS c ON c.customer_id = o.customer_id" if plan.region_filter else ""
        sql = (
            "SELECT COUNT(o.order_id) AS order_count,"
            " ROUND(COALESCE(SUM(o.total_amount), 0), 2) AS total_revenue"
            f" FROM orders AS o {join_sql} {where_sql} LIMIT %(row_limit)s"
        )
        return GeneratedSQL(
            sql=sql,
            params=params,
            explanation="Aggregate count and gross revenue of qualifying orders.",
            referenced_tables=["orders", "customers"] if plan.region_filter else ["orders"],
            referenced_columns=["order_id", "order_date", "status", "total_amount"] + (["region"] if plan.region_filter else []),
        )

    async def summarize_result(
        self,
        plan: QueryPlan,
        columns: list[str],
        rows: list[dict[str, Any]],
        row_count: int,
        truncated: bool,
    ) -> tuple[str, str]:
        period = plan.date_bounds.label
        if row_count == 0:
            return (
                "No matching records found",
                f"No records matched the confirmed filters for {period}. This means the query ran cleanly but returned zero rows under the chosen definition — not that the database is missing data.",
            )

        cat = plan.question_category
        if row_count == 1 and cat in ("order_count", "total_revenue", "new_customers", "customer_count", "avg_order_value"):
            r = rows[0]
            if cat == "new_customers":
                val = r.get("new_customers", 0)
                basis = "first-ever completed order" if plan.metric == "first_purchase_customers" else "account creation date"
                return (
                    f"{val:,} new customers ({period})",
                    f"Found {val:,} new customers in {period} based on {basis}.",
                )
            if cat == "customer_count":
                val = r.get("customer_count", 0)
                return f"{val:,} customers", f"There are {val:,} customers matching the selected filters."
            if cat == "avg_order_value":
                aov = r.get("avg_order_value", 0) or 0
                cnt = r.get("order_count", 0) or 0
                return (
                    f"Average order value: ${aov:,.2f}",
                    f"Across {cnt:,} {plan.order_status_filter or 'all'} orders in {period}, the average gross order value is ${aov:,.2f}.",
                )
            cnt = r.get("order_count", 0) or 0
            rev = r.get("total_revenue", 0) or 0
            if cat == "total_revenue":
                return (
                    f"Total revenue: ${rev:,.2f}",
                    f"Total gross revenue for {period} is ${rev:,.2f} across {cnt:,} {plan.order_status_filter or 'all'} orders.",
                )
            return (
                f"{cnt:,} orders ({period})",
                f"There were {cnt:,} {plan.order_status_filter or 'all'} orders in {period}, totaling ${rev:,.2f} in gross order value.",
            )

        if cat == "lost_customers":
            days = plan.inactivity_days or 90
            return (
                f"{row_count} lost customers identified",
                f"Returned {row_count} customer(s) matching '{plan.definition_name or plan.metric}' (window: {days} days)."
                + (" Results were capped at the row limit." if truncated else ""),
            )

        if cat == "best_customers":
            top = rows[0]
            top_name = top.get("customer_name", "Top customer")
            metric_label = {
                "total_revenue": f"${float(top.get('total_revenue', 0) or 0):,.2f} in revenue",
                "order_count": f"{top.get('order_count', 0)} completed orders",
                "repeat_orders": f"{top.get('order_count', 0)} repeat completed orders",
                "avg_order_value": f"${float(top.get('avg_order_value', 0) or 0):,.2f} average order value",
            }.get(plan.metric, "top rank")
            return (
                f"Top {row_count} customers — #1: {top_name}",
                f"Ranked by {plan.metric.replace('_', ' ')} for {period}. {top_name} leads with {metric_label}.",
            )

        if cat in ("monthly_order_count", "revenue_trend"):
            total_orders = sum(int(r.get("order_count", 0) or 0) for r in rows)
            total_rev = sum(float(r.get("total_revenue", 0) or 0) for r in rows)
            return (
                f"{row_count} months shown ({total_orders:,} orders)",
                f"Across {row_count} month(s) in {period}, there were {total_orders:,} {plan.order_status_filter or 'all'} orders totaling ${total_rev:,.2f}.",
            )

        if cat == "payment_status_by_month":
            succ = sum(int(r.get("succeeded_count", 0) or 0) for r in rows)
            fail = sum(int(r.get("failed_count", 0) or 0) for r in rows)
            return (
                f"{succ:,} succeeded vs {fail:,} failed payments",
                f"Across {row_count} month(s) in {period}, payments recorded {succ:,} succeeded and {fail:,} failed attempts.",
            )

        return (
            f"{row_count} result row(s) returned",
            f"Query executed successfully for {period} and returned {row_count} row(s)."
            + (" Results were capped at the configured maximum." if truncated else ""),
        )
