from __future__ import annotations

from app.core.config import Settings
from app.models.clarification import ClarificationDecision
from app.models.intent import IntentExtraction
from app.models.query_plan import QueryPlan
from app.services.date_policy import resolve_date_range


class QueryPlanBuilder:
    """Converts a confirmed IntentExtraction + ClarificationDecision into a typed QueryPlan."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def build(
        self,
        original_question: str,
        intent: IntentExtraction,
        decision: ClarificationDecision,
    ) -> QueryPlan:
        dialect = self.settings.db_backend
        tz_name = self.settings.app_timezone
        date_key = decision.date_range or intent.date_range or "all_time"
        date_bounds = resolve_date_range(date_key, tz_name=tz_name, dialect=dialect)

        cat = intent.question_category
        metric = decision.metric or intent.metric or "order_count"
        inactivity_days = intent.inactivity_days or (90 if cat == "lost_customers" else None)
        exclude_never = (
            intent.exclude_never_ordered
            if intent.exclude_never_ordered is not None
            else (True if cat == "lost_customers" and metric == "inactive_by_orders" else None)
        )

        tables_needed = self._infer_tables(cat, intent.region_filter)
        assumptions: list[str] = []

        if self.settings.db_backend == "sqlite":
            assumptions.append("Executed against local synthetic/demo database (not live company data).")
        if date_bounds.policy in ("calendar_month", "calendar_quarter", "calendar_year"):
            assumptions.append(f"Date boundary policy: {date_bounds.policy.replace('_', ' ')} in {tz_name}.")
        if intent.order_status_filter and intent.order_status_filter != "all":
            assumptions.append(f"Order status filter: {intent.order_status_filter} orders only.")
        if intent.region_filter:
            assumptions.append(f"Region filter: {intent.region_filter}.")
        if intent.transparency_note:
            assumptions.append(intent.transparency_note)

        def_key: str | None = None
        def_name: str | None = None
        if cat == "lost_customers":
            def_key = "lost_customer"
            def_name = {
                "inactive_by_orders": f"Inactive by completed orders ({inactivity_days}d window)",
                "declining_revenue": f"Declining revenue (last {inactivity_days}d vs prior {inactivity_days}d)",
                "stopped_repeat": f"Stopped repeat purchasing (2+ completed orders, none in {inactivity_days}d)",
            }.get(metric, metric)
            if metric == "inactive_by_orders":
                assumptions.append(
                    "Excluded customers who never placed an order."
                    if exclude_never
                    else "Included registered accounts with zero prior orders."
                )
        elif cat == "new_customers":
            def_key = "new_customer"
            def_name = (
                "First-ever completed order"
                if metric == "first_purchase_customers"
                else "Account signup date (created_at)"
            )
        elif cat == "best_customers":
            def_key = "best_customer"
            def_name = f"Ranked by {metric.replace('_', ' ')}"
        elif cat in ("total_revenue", "revenue_trend", "regional_revenue", "regional_monthly_revenue"):
            def_key = "revenue"
            def_name = f"Gross completed-order revenue ({self.settings.default_currency})"

        resolved_summary = self._summarize_plan(cat, metric, date_bounds.label, inactivity_days, exclude_never, intent.limit)

        return QueryPlan(
            question_category=cat,
            original_question=original_question,
            resolved_summary=resolved_summary,
            entity=intent.entity or "orders",
            metric=metric,
            definition_key=def_key,
            definition_name=def_name,
            date_bounds=date_bounds,
            inactivity_days=inactivity_days,
            exclude_never_ordered=exclude_never,
            order_status_filter=intent.order_status_filter,
            payment_status_filter=intent.payment_status_filter,
            region_filter=intent.region_filter,
            filters=intent.filters,
            group_by=intent.group_by,
            sort_by=intent.sort_by,
            sort_direction=intent.sort_direction,
            limit=min(intent.limit or self.settings.db_max_rows, self.settings.db_max_rows),
            tables_needed=tables_needed,
            assumptions=assumptions,
        )

    @staticmethod
    def _infer_tables(category: str, region_filter: str | None) -> list[str]:
        if category in ("lost_customers", "best_customers", "repeat_customers", "regional_revenue", "regional_monthly_revenue"):
            return ["customers", "orders"]
        if category in ("payment_status_by_month", "payment_status_summary", "payment_by_method"):
            return ["payments"]
        if category == "customer_count":
            return ["customers"]
        if category == "new_customers":
            return ["customers", "orders"]
        if region_filter:
            return ["customers", "orders"]
        return ["orders"]

    @staticmethod
    def _summarize_plan(
        cat: str,
        metric: str,
        period_label: str,
        days: int | None,
        exclude_never: bool | None,
        limit: int | None,
    ) -> str:
        if cat == "lost_customers":
            if metric == "declining_revenue":
                return f"Customers whose completed-order revenue in the last {days} days is lower than the preceding {days} days."
            if metric == "stopped_repeat":
                return f"Customers with 2+ prior completed orders and none in the last {days} days."
            excl = "excluding never-ordered accounts" if exclude_never else "including never-ordered accounts"
            return f"Customers with no completed orders in the last {days} days ({excl})."
        if cat == "best_customers":
            n = limit or 10
            return f"Top {n} customers ranked by {metric.replace('_', ' ')} for {period_label}."
        if cat == "new_customers":
            basis = "first-ever completed order" if metric == "first_purchase_customers" else "account creation date"
            return f"Count of new customers ({basis}) for {period_label}."
        if cat == "payment_status_by_month":
            return f"Monthly counts of payment statuses for {period_label}."
        if cat == "monthly_order_count":
            return f"Monthly order counts and gross revenue for {period_label}."
        return f"{metric.replace('_', ' ').capitalize()} for {period_label}."
