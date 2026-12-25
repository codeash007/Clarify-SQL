from __future__ import annotations

import pytest

from app.models.intent import IntentExtraction
from app.services.clarification_service import ClarificationEngine


def test_lost_customers_requires_definition_first():
    engine = ClarificationEngine()
    intent = IntentExtraction(
        intent="Identify lost or inactive customers",
        question_category="lost_customers",
        entity="customers",
        metric=None,
    )
    decision = engine.evaluate(intent, definitions={})
    assert decision.status == "needs_clarification"
    assert "lost_customer_definition" in decision.missing_information
    assert len(decision.options) == 3
    assert decision.default_option_label is not None


def test_lost_customers_asks_window_then_exclude_never_ordered():
    engine = ClarificationEngine()
    intent_no_days = IntentExtraction(
        intent="Identify lost or inactive customers",
        question_category="lost_customers",
        entity="customers",
        metric="inactive_by_orders",
        inactivity_days=None,
    )
    d1 = engine.evaluate(intent_no_days, definitions={})
    assert d1.status == "needs_clarification"
    assert "inactivity_window_days" in d1.missing_information

    intent_no_excl = IntentExtraction(
        intent="Identify lost or inactive customers",
        question_category="lost_customers",
        entity="customers",
        metric="inactive_by_orders",
        inactivity_days=90,
        exclude_never_ordered=None,
    )
    d2 = engine.evaluate(intent_no_excl, definitions={})
    assert d2.status == "needs_clarification"
    assert "exclude_never_ordered" in d2.missing_information

    intent_ready = intent_no_excl.model_copy(update={"exclude_never_ordered": True})
    d3 = engine.evaluate(intent_ready, definitions={})
    assert d3.status == "ready"


def test_best_customers_clarifies_metric_then_period():
    engine = ClarificationEngine()
    intent = IntentExtraction(
        intent="Rank top customers",
        question_category="best_customers",
        entity="customers",
        metric=None,
        date_range=None,
    )
    d1 = engine.evaluate(intent, definitions={})
    assert d1.status == "needs_clarification"
    assert "ranking_metric" in d1.missing_information

    d2 = engine.evaluate(intent.model_copy(update={"metric": "total_revenue"}), definitions={})
    assert d2.status == "needs_clarification"
    assert "date_range" in d2.missing_information

    d3 = engine.evaluate(
        intent.model_copy(update={"metric": "total_revenue", "date_range": "this_quarter"}),
        definitions={},
    )
    assert d3.status == "ready"


def test_unsupported_prediction_is_honestly_refused():
    engine = ClarificationEngine()
    intent = IntentExtraction(
        intent="Predictive churn",
        question_category="unsupported",
        is_unsupported=True,
        unsupported_reason="No churn prediction model.",
        suggested_alternatives=["Show customers with no completed orders in the last 90 days."],
    )
    decision = engine.evaluate(intent, definitions={})
    assert decision.status == "unsupported"
    assert len(decision.suggested_alternatives) == 1


def test_direct_mode_bypasses_clarification():
    engine = ClarificationEngine()
    intent = IntentExtraction(
        intent="Identify lost customers",
        question_category="lost_customers",
        entity="customers",
        metric=None,
    )
    decision = engine.evaluate(intent, definitions={}, force_direct=True)
    assert decision.status == "ready"
