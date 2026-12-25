from __future__ import annotations

from typing import Any

from app.models.clarification import ClarificationDecision
from app.models.intent import AmbiguityDimension, ClarificationOption, IntentExtraction


class ClarificationEngine:
    """Policy-driven Clarification Engine (PRD Section 7).

    Never relies on self-reported LLM confidence scores; explicitly checks whether
    material fields (metric, threshold, entity inclusion, baseline, period) are resolved.
    """

    def evaluate(
        self,
        intent: IntentExtraction,
        definitions: dict[str, dict[str, Any]],
        force_direct: bool = False,
    ) -> ClarificationDecision:
        if intent.is_unsupported or intent.question_category == "unsupported":
            return ClarificationDecision(
                status="unsupported",
                intent=intent.intent,
                entity=intent.entity,
                metric=intent.metric,
                date_range=intent.date_range,
                unsupported_reason=intent.unsupported_reason
                or "This request cannot be answered safely with the connected database schema.",
                suggested_alternatives=intent.suggested_alternatives,
            )

        if force_direct:
            return ClarificationDecision(
                status="ready",
                intent=intent.intent,
                entity=intent.entity,
                metric=intent.metric or self._fallback_metric(intent.question_category),
                date_range=intent.date_range or "all_time",
                filters=intent.filters,
                group_by=intent.group_by,
                sort_by=intent.sort_by,
                limit=intent.limit or 100,
                transparency_note=intent.transparency_note,
            )

        cat = intent.question_category

        # 1. Lost / inactive customers — PRD Appendix A1 exact multi-step flow
        if cat == "lost_customers":
            if not intent.metric:
                return ClarificationDecision(
                    status="needs_clarification",
                    intent=intent.intent,
                    entity="customers",
                    missing_information=["lost_customer_definition"],
                    ambiguity_dimensions=[AmbiguityDimension.METRIC],
                    question_to_user='What should "lost customer" mean for this report?',
                    options=[
                        ClarificationOption(
                            id="inactive_90d",
                            label="No completed orders in the last 90 days",
                            description="Prior buyers who haven't completed an order recently",
                            value="No completed orders in the last 90 days",
                        ),
                        ClarificationOption(
                            id="declining_revenue",
                            label="Declining revenue vs earlier period",
                            description="Customers whose recent 90-day spend dropped below the prior 90 days",
                            value="Revenue has declined compared with an earlier period",
                        ),
                        ClarificationOption(
                            id="stopped_repeat",
                            label="Stopped repeat purchasing",
                            description="Customers with 2+ prior completed orders who stopped ordering",
                            value="Customers who used to order repeatedly (2+ orders) but have stopped",
                        ),
                    ],
                    default_option_label="Use default (no completed orders in last 90 days, excluding never-ordered accounts)",
                )

            if intent.inactivity_days is None:
                return ClarificationDecision(
                    status="needs_clarification",
                    intent=intent.intent,
                    entity="customers",
                    metric=intent.metric,
                    missing_information=["inactivity_window_days"],
                    ambiguity_dimensions=[AmbiguityDimension.THRESHOLD],
                    question_to_user="How many days should I use for the inactivity window?",
                    options=[
                        ClarificationOption(id="30d", label="Last 30 days", value="30 days"),
                        ClarificationOption(id="60d", label="Last 60 days", value="60 days"),
                        ClarificationOption(id="90d", label="Last 90 days (recommended)", value="90 days"),
                        ClarificationOption(id="180d", label="Last 180 days", value="180 days"),
                    ],
                    default_option_label="Use default (90 days)",
                )

            if intent.metric == "inactive_by_orders" and intent.exclude_never_ordered is None:
                return ClarificationDecision(
                    status="needs_clarification",
                    intent=intent.intent,
                    entity="customers",
                    metric=intent.metric,
                    date_range=intent.date_range,
                    missing_information=["exclude_never_ordered"],
                    ambiguity_dimensions=[AmbiguityDimension.ENTITY],
                    question_to_user=(
                        f"I'll look for customers with no completed order in the last {intent.inactivity_days} days. "
                        "Should customers who have never placed an order be excluded?"
                    ),
                    options=[
                        ClarificationOption(
                            id="exclude_never",
                            label="Yes, exclude never-ordered accounts",
                            description="Only return customers with at least one prior completed order",
                            value="Yes, exclude them",
                        ),
                        ClarificationOption(
                            id="include_never",
                            label="No, include all registered accounts",
                            description="Include signups who have never placed an order",
                            value="No, include never-ordered accounts",
                        ),
                    ],
                    default_option_label="Use default (exclude never-ordered accounts)",
                )

        # 2. Best / top customers — PRD Appendix A2
        if cat == "best_customers":
            if not intent.metric:
                return ClarificationDecision(
                    status="needs_clarification",
                    intent=intent.intent,
                    entity="customers",
                    missing_information=["ranking_metric"],
                    ambiguity_dimensions=[AmbiguityDimension.METRIC, AmbiguityDimension.RANKING],
                    question_to_user='Which measure should define "best" customers?',
                    options=[
                        ClarificationOption(
                            id="total_revenue",
                            label="Total revenue (completed orders)",
                            description="Highest cumulative gross spend",
                            value="Total revenue",
                        ),
                        ClarificationOption(
                            id="order_count",
                            label="Number of completed orders",
                            description="Most frequently ordering customers",
                            value="Number of completed orders",
                        ),
                        ClarificationOption(
                            id="repeat_orders",
                            label="Repeat-purchase activity",
                            description="Customers with 2+ completed orders ranked by order count",
                            value="Repeat-purchase activity",
                        ),
                    ],
                    default_option_label="Use default (top 10 by total revenue, all time)",
                )

            if not intent.date_range:
                return ClarificationDecision(
                    status="needs_clarification",
                    intent=intent.intent,
                    entity="customers",
                    metric=intent.metric,
                    missing_information=["date_range"],
                    ambiguity_dimensions=[AmbiguityDimension.TIME],
                    question_to_user="What time period should I use to rank these customers?",
                    options=[
                        ClarificationOption(id="all_time", label="All available history", value="all available history"),
                        ClarificationOption(id="this_year", label="This year", value="this year"),
                        ClarificationOption(id="this_quarter", label="This quarter", value="this quarter"),
                        ClarificationOption(id="last_90_days", label="Last 90 days", value="last 90 days"),
                    ],
                    default_option_label="Use default (all available history)",
                )

        # 3. Revenue drop comparison without baseline
        if cat == "revenue_trend" and intent.comparison_baseline is None and "drop" in intent.intent.lower():
            return ClarificationDecision(
                status="needs_clarification",
                intent=intent.intent,
                entity="orders",
                metric="total_revenue",
                missing_information=["comparison_baseline"],
                ambiguity_dimensions=[AmbiguityDimension.COMPARISON],
                question_to_user="Which earlier period should I compare revenue against?",
                options=[
                    ClarificationOption(id="prev_month", label="Previous calendar month", value="previous month"),
                    ClarificationOption(id="prev_quarter", label="Previous quarter", value="previous quarter"),
                    ClarificationOption(id="yoy", label="Same month last year", value="same month last year"),
                ],
                default_option_label="Use default (last 6 calendar months trend)",
            )

        # 4. Bare order_count or total_revenue without date range
        if cat in ("order_count", "total_revenue") and not intent.date_range:
            return ClarificationDecision(
                status="needs_clarification",
                intent=intent.intent,
                entity="orders",
                metric=intent.metric,
                missing_information=["date_range"],
                ambiguity_dimensions=[AmbiguityDimension.TIME],
                question_to_user="Which time period should I calculate this for?",
                options=[
                    ClarificationOption(id="last_month", label="Last calendar month", value="last month"),
                    ClarificationOption(id="this_quarter", label="This quarter", value="this quarter"),
                    ClarificationOption(id="this_year", label="This year", value="this year"),
                    ClarificationOption(id="all_time", label="All available history", value="all available history"),
                ],
                default_option_label="Use default (all available history)",
            )

        return ClarificationDecision(
            status="ready",
            intent=intent.intent,
            entity=intent.entity,
            metric=intent.metric,
            date_range=intent.date_range or "all_time",
            filters=intent.filters,
            group_by=intent.group_by,
            sort_by=intent.sort_by,
            limit=intent.limit or 100,
            transparency_note=intent.transparency_note,
        )

    @staticmethod
    def _fallback_metric(category: str) -> str:
        return {
            "lost_customers": "inactive_by_orders",
            "best_customers": "total_revenue",
            "new_customers": "account_signups",
            "order_count": "order_count",
            "total_revenue": "total_revenue",
        }.get(category, "count")
