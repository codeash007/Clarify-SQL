from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from app.core.config import Settings
from app.core.logging import configure_logging
from app.core.security import detect_prompt_injection_or_unsafe_intent, hash_sql
from app.database.repository import QueryExecutionError, ReadOnlyRepository
from app.database.schema_introspector import SchemaIntrospector
from app.models.intent import ConversationState, IntentExtraction
from app.models.query_plan import ConfidenceChecklist, QueryPlan
from app.models.response import (
    ClarificationPromptPayload,
    QueryResultPayload,
    StateTransition,
    TurnResponse,
)
from app.providers.base import ProviderError
from app.providers.factory import build_provider
from app.services.audit_service import AuditAndDefinitionsService
from app.services.clarification_service import ClarificationEngine
from app.services.query_plan_service import QueryPlanBuilder
from app.services.sql_validation_service import SQLValidationService

logger = configure_logging()


@dataclass
class ConversationSession:
    conversation_id: str
    original_question: str
    clarification_history: list[dict[str, str]] = field(default_factory=list)
    last_question_asked: str | None = None
    last_default_value: str | None = None
    last_result: QueryResultPayload | None = None
    last_mode: str = "clarify_first"
    history_turns: list[TurnResponse] = field(default_factory=list)


class QueryOrchestrator:
    """Coordinates the full clarification-first Text-to-SQL lifecycle (PRD Section 7.4 & 8.1)."""

    def __init__(
        self,
        settings: Settings,
        introspector: SchemaIntrospector,
        repository: ReadOnlyRepository,
        audit_service: AuditAndDefinitionsService,
    ) -> None:
        self.settings = settings
        self.introspector = introspector
        self.repository = repository
        self.audit_service = audit_service
        self.clarifier = ClarificationEngine()
        self.plan_builder = QueryPlanBuilder(settings)
        self.validator = SQLValidationService(settings)
        self.sessions: dict[str, ConversationSession] = {}

    async def handle_ask(self, question: str, conversation_id: str | None = None, mode: str = "clarify_first") -> TurnResponse:
        q = (question or "").strip()
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        cid = conversation_id or f"conv-{uuid.uuid4().hex[:10]}"
        transitions = [StateTransition(state=ConversationState.RECEIVED, label="Received question")]

        if not q:
            return TurnResponse(
                request_id=req_id,
                conversation_id=cid,
                state=ConversationState.FAILED,
                original_question="",
                state_history=transitions,
                error_message="Please enter a business question in plain English before submitting.",
                error_category="empty_input",
                provider_used=self.settings.llm_provider,
                db_backend=self.settings.db_backend,
            )

        session = ConversationSession(
            conversation_id=cid,
            original_question=q,
            last_mode=mode,
        )
        self.sessions[cid] = session
        return await self._process_session(session, req_id, transitions, mode=mode)

    async def handle_clarify(
        self,
        conversation_id: str,
        answer: str,
        use_default: bool = False,
    ) -> TurnResponse:
        req_id = f"req-{uuid.uuid4().hex[:10]}"
        session = self.sessions.get(conversation_id)
        if not session:
            return TurnResponse(
                request_id=req_id,
                conversation_id=conversation_id,
                state=ConversationState.FAILED,
                original_question="",
                error_message="That conversation session was not found. Please start a new question.",
                error_category="session_missing",
                provider_used=self.settings.llm_provider,
                db_backend=self.settings.db_backend,
            )

        resolved_answer = (
            session.last_default_value or "use default"
            if use_default
            else (answer or "").strip()
        )
        if not resolved_answer:
            return TurnResponse(
                request_id=req_id,
                conversation_id=conversation_id,
                state=ConversationState.WAITING_FOR_USER,
                original_question=session.original_question,
                error_message="Please choose an option, enter a clarification answer, or click 'Use default'.",
                error_category="empty_clarification",
                provider_used=self.settings.llm_provider,
                db_backend=self.settings.db_backend,
            )

        session.clarification_history.append(
            {"question": session.last_question_asked or "", "answer": resolved_answer}
        )
        transitions = [
            StateTransition(state=ConversationState.WAITING_FOR_USER, label="Clarification received", detail=resolved_answer),
        ]
        return await self._process_session(session, req_id, transitions, mode=session.last_mode)

    async def _process_session(
        self,
        session: ConversationSession,
        req_id: str,
        transitions: list[StateTransition],
        mode: str = "clarify_first",
    ) -> TurnResponse:
        q = session.original_question
        provider_name = self.settings.llm_provider
        checklist = ConfidenceChecklist()

        # 1. Pre-flight prompt-injection / destructive input check
        safety_block = detect_prompt_injection_or_unsafe_intent(q)
        if safety_block:
            transitions.append(StateTransition(state=ConversationState.BLOCKED, label="Blocked by safety policy"))
            self.audit_service.record_audit(
                request_id=req_id,
                conversation_id=session.conversation_id,
                question=q,
                state=ConversationState.BLOCKED.value,
                provider_used=provider_name,
                error_category="unsafe_input",
            )
            resp = TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.BLOCKED,
                original_question=q,
                state_history=transitions,
                error_message=safety_block,
                error_category="unsafe_input",
                suggested_alternatives=[
                    "How many orders were placed last month?",
                    "Show customers with no completed orders in the last 90 days.",
                ],
                confidence_checklist=checklist,
                provider_used=provider_name,
                db_backend=self.settings.db_backend,
            )
            session.history_turns.append(resp)
            return resp

        # 2. Build provider
        try:
            provider = build_provider(self.settings)
        except ProviderError as exc:
            transitions.append(StateTransition(state=ConversationState.FAILED, label="LLM provider unavailable"))
            return TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.FAILED,
                original_question=q,
                state_history=transitions,
                error_message=exc.user_message,
                error_category="provider_unavailable",
                provider_used=provider_name,
                db_backend=self.settings.db_backend,
            )

        # 3. ANALYSING — Schema grounding & Intent extraction
        transitions.append(StateTransition(state=ConversationState.ANALYSING, label="Analysing intent & schema"))
        schema_context = self.introspector.render_prompt_context()
        definitions = self.audit_service.get_definitions_map()
        current_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        try:
            intent: IntentExtraction = await provider.extract_intent(
                question=q,
                clarification_history=session.clarification_history,
                schema_context=schema_context,
                definitions=definitions,
                current_date=current_date,
                timezone_name=self.settings.app_timezone,
            )
        except ProviderError as exc:
            logger.warning("Intent extraction failed for %s: %s", req_id, exc.user_message)
            transitions.append(StateTransition(state=ConversationState.FAILED, label="LLM service unavailable"))
            return TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.FAILED,
                original_question=q,
                state_history=transitions,
                error_message="The AI model service is temporarily unavailable. Your question has been kept — please retry.",
                error_category="llm_unavailable",
                provider_used=provider.name,
                db_backend=self.settings.db_backend,
            )

        # 4. Clarification Decision
        decision = self.clarifier.evaluate(
            intent=intent,
            definitions=definitions,
            force_direct=(mode == "direct"),
        )

        if decision.status == "unsupported":
            transitions.append(StateTransition(state=ConversationState.UNSUPPORTED, label="Unsupported request"))
            self.audit_service.record_audit(
                request_id=req_id,
                conversation_id=session.conversation_id,
                question=q,
                state=ConversationState.UNSUPPORTED.value,
                provider_used=provider.name,
                error_category="unsupported",
            )
            resp = TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.UNSUPPORTED,
                original_question=q,
                state_history=transitions,
                clarification_decision=decision,
                error_message=decision.unsupported_reason,
                error_category="unsupported",
                suggested_alternatives=decision.suggested_alternatives,
                confidence_checklist=checklist,
                provider_used=provider.name,
                db_backend=self.settings.db_backend,
            )
            session.history_turns.append(resp)
            return resp

        if decision.status == "needs_clarification":
            transitions.append(StateTransition(state=ConversationState.NEEDS_CLARIFICATION, label="Ambiguity detected"))
            transitions.append(StateTransition(state=ConversationState.WAITING_FOR_USER, label="Waiting for clarification"))
            session.last_question_asked = decision.question_to_user
            session.last_default_value = decision.options[0].value if decision.options else "use default"
            if decision.default_option_label and "90 days" in decision.default_option_label and "exclud" in decision.default_option_label:
                session.last_default_value = "No completed orders in the last 90 days. Yes, exclude never-ordered accounts."
            elif decision.default_option_label and "90 days" in decision.default_option_label:
                session.last_default_value = "90 days"
            elif decision.default_option_label and "exclud" in decision.default_option_label:
                session.last_default_value = "Yes, exclude them"
            elif decision.default_option_label and "total revenue" in decision.default_option_label:
                session.last_default_value = "Total revenue for all available history"

            self.audit_service.record_audit(
                request_id=req_id,
                conversation_id=session.conversation_id,
                question=q,
                state=ConversationState.NEEDS_CLARIFICATION.value,
                provider_used=provider.name,
            )
            resp = TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.NEEDS_CLARIFICATION,
                original_question=q,
                state_history=transitions,
                clarification=ClarificationPromptPayload(
                    question=decision.question_to_user or "Could you clarify what you mean?",
                    options=[opt.model_dump() for opt in decision.options],
                    missing_information=decision.missing_information,
                    ambiguity_dimensions=[d.value for d in decision.ambiguity_dimensions],
                    default_option_label=decision.default_option_label,
                    allow_custom=True,
                ),
                clarification_decision=decision,
                confidence_checklist=checklist,
                provider_used=provider.name,
                db_backend=self.settings.db_backend,
            )
            session.history_turns.append(resp)
            return resp

        # 5. READY -> Build typed QueryPlan
        checklist.required_fields_resolved = True
        checklist.business_definitions_known = True
        plan: QueryPlan = self.plan_builder.build(q, intent, decision)
        transitions.append(StateTransition(state=ConversationState.READY, label="Query plan confirmed", detail=plan.resolved_summary))

        # 6. GENERATING_SQL + VALIDATING_SQL (at most 1 controlled regeneration!)
        transitions.append(StateTransition(state=ConversationState.GENERATING_SQL, label="Generating parameterized SQL"))
        allowed_map = self.introspector.get_allowed_map(refresh=False)
        all_cols_map = self.introspector.get_all_table_columns(refresh=False)
        regenerated_once = False
        validation = None
        gen_sql = None

        for attempt in range(2):
            feedback = "; ".join(validation.issues) if (attempt == 1 and validation) else None
            if attempt == 1:
                regenerated_once = True
                transitions.append(StateTransition(state=ConversationState.GENERATING_SQL, label="Regenerating SQL once after validation feedback"))
            try:
                gen_sql = await provider.generate_sql(
                    plan=plan,
                    schema_context=schema_context,
                    dialect=self.settings.db_backend,
                    max_rows=self.settings.db_max_rows,
                    validation_feedback=feedback,
                )
            except ProviderError as exc:
                transitions.append(StateTransition(state=ConversationState.FAILED, label="SQL generation failed"))
                return TurnResponse(
                    request_id=req_id,
                    conversation_id=session.conversation_id,
                    state=ConversationState.FAILED,
                    original_question=q,
                    resolved_interpretation=plan.resolved_summary,
                    state_history=transitions,
                    query_plan=plan,
                    error_message=exc.user_message,
                    error_category="llm_unavailable",
                    provider_used=provider.name,
                    db_backend=self.settings.db_backend,
                )

            transitions.append(StateTransition(state=ConversationState.VALIDATING_SQL, label="Validating SQL AST & policy"))
            validation = self.validator.validate(
                sql=gen_sql.sql,
                allowed_map=allowed_map,
                all_columns_map=all_cols_map,
                dialect=self.settings.db_backend,
            )

            # Unknown object? Refresh schema cache once before concluding missing
            if not validation.is_valid and validation.error_category == "unknown_object" and attempt == 0:
                allowed_map = self.introspector.get_allowed_map(refresh=True)
                all_cols_map = self.introspector.get_all_table_columns(refresh=True)
                validation = self.validator.validate(
                    sql=gen_sql.sql,
                    allowed_map=allowed_map,
                    all_columns_map=all_cols_map,
                    dialect=self.settings.db_backend,
                )

            if validation.is_valid:
                break

            # Do not regenerate for clearly prohibited writes/sensitive column attempts
            if validation.error_category in ("write_blocked", "multi_statement", "unsafe_function", "sensitive_column"):
                break

        if not validation or not validation.is_valid or not gen_sql or not validation.normalized_sql:
            reason = "; ".join(validation.issues) if validation else "SQL validation failed."
            err_cat = validation.error_category if validation else "validation_failed"
            transitions.append(StateTransition(state=ConversationState.BLOCKED, label="Blocked by SQL validator", detail=reason))
            self.audit_service.record_audit(
                request_id=req_id,
                conversation_id=session.conversation_id,
                question=q,
                state=ConversationState.BLOCKED.value,
                provider_used=provider.name,
                query_plan_json=plan.model_dump_json(),
                error_category=err_cat,
            )
            return TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.BLOCKED,
                original_question=q,
                resolved_interpretation=plan.resolved_summary,
                state_history=transitions,
                query_plan=plan,
                error_message=f"Query blocked before execution: {reason}",
                error_category=err_cat,
                confidence_checklist=checklist,
                provider_used=provider.name,
                db_backend=self.settings.db_backend,
                regenerated_once=regenerated_once,
            )

        checklist.schema_references_grounded = True
        checklist.sql_validation_passed = True

        # 7. EXECUTING (strictly read-only, parameterized, bounded)
        transitions.append(StateTransition(state=ConversationState.EXECUTING, label="Executing read-only query"))
        try:
            exec_res = self.repository.execute_query(
                sql=validation.normalized_sql,
                params=gen_sql.params,
                max_rows=plan.limit,
            )
        except QueryExecutionError as exc:
            transitions.append(StateTransition(state=ConversationState.FAILED, label="Execution failed", detail=exc.category))
            self.audit_service.record_audit(
                request_id=req_id,
                conversation_id=session.conversation_id,
                question=q,
                state=ConversationState.FAILED.value,
                provider_used=provider.name,
                query_plan_json=plan.model_dump_json(),
                sql_hash=hash_sql(validation.normalized_sql),
                error_category=exc.category,
            )
            return TurnResponse(
                request_id=req_id,
                conversation_id=session.conversation_id,
                state=ConversationState.FAILED,
                original_question=q,
                resolved_interpretation=plan.resolved_summary,
                state_history=transitions,
                query_plan=plan,
                error_message=exc.user_message,
                error_category=exc.category,
                confidence_checklist=checklist,
                provider_used=provider.name,
                db_backend=self.settings.db_backend,
                regenerated_once=regenerated_once,
            )

        checklist.result_plausible = exec_res.row_count >= 0 and len(exec_res.columns) > 0

        # 8. Answer synthesis (grounded strictly in returned rows)
        try:
            headline, summary = await provider.summarize_result(
                plan=plan,
                columns=exec_res.columns,
                rows=exec_res.rows,
                row_count=exec_res.row_count,
                truncated=exec_res.truncated,
            )
        except ProviderError:
            headline = f"{exec_res.row_count} row(s) returned"
            summary = f"Query ran cleanly for {plan.date_bounds.label}."

        sql_h = hash_sql(validation.normalized_sql)
        applied_filters = [f"Period: {plan.date_bounds.label}"]
        if plan.order_status_filter and plan.order_status_filter != "all":
            applied_filters.append(f"Order status: {plan.order_status_filter}")
        if plan.payment_status_filter:
            applied_filters.append(f"Payment status: {plan.payment_status_filter}")
        if plan.region_filter:
            applied_filters.append(f"Region: {plan.region_filter}")
        if plan.inactivity_days:
            applied_filters.append(f"Inactivity window: {plan.inactivity_days} days")

        chart_hint = self._build_chart_hint(plan, exec_res.columns, exec_res.rows)
        result_payload = QueryResultPayload(
            headline=headline,
            summary=summary,
            columns=exec_res.columns,
            rows=exec_res.rows,
            row_count=exec_res.row_count,
            execution_ms=exec_res.execution_ms,
            sql=validation.normalized_sql,
            sql_hash=sql_h,
            params=gen_sql.params,
            tables_used=validation.referenced_tables,
            period_label=plan.date_bounds.label,
            applied_filters=applied_filters,
            assumptions=plan.assumptions,
            metric_definition=plan.definition_name,
            truncated=exec_res.truncated,
            is_demo_data=(self.settings.db_backend == "sqlite"),
            chart_hint=chart_hint,
        )
        session.last_result = result_payload

        transitions.append(StateTransition(state=ConversationState.ANSWERED, label="Answered"))
        self.audit_service.record_audit(
            request_id=req_id,
            conversation_id=session.conversation_id,
            question=q,
            state=ConversationState.ANSWERED.value,
            provider_used=provider.name,
            query_plan_json=plan.model_dump_json(),
            sql_hash=sql_h,
            row_count=exec_res.row_count,
            execution_ms=exec_res.execution_ms,
        )

        resp = TurnResponse(
            request_id=req_id,
            conversation_id=session.conversation_id,
            state=ConversationState.ANSWERED,
            original_question=q,
            resolved_interpretation=plan.resolved_summary,
            state_history=transitions,
            clarification_decision=decision,
            query_plan=plan,
            result=result_payload,
            confidence_checklist=checklist,
            provider_used=provider.name,
            db_backend=self.settings.db_backend,
            regenerated_once=regenerated_once,
        )
        session.history_turns.append(resp)
        return resp

    def export_csv(self, conversation_id: str) -> str | None:
        session = self.sessions.get(conversation_id)
        if not session or not session.last_result:
            return None
        res = session.last_result
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=res.columns)
        writer.writeheader()
        for row in res.rows[: self.settings.db_max_rows]:
            writer.writerow(row)
        return output.getvalue()

    @staticmethod
    def _build_chart_hint(plan: QueryPlan, columns: list[str], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        if len(rows) < 2:
            return None
        if "month" in columns:
            if "succeeded_count" in columns and "failed_count" in columns:
                return {"type": "grouped_bar", "x": "month", "series": ["succeeded_count", "failed_count"]}
            if "order_count" in columns:
                return {"type": "bar", "x": "month", "series": ["order_count"]}
            if "total_revenue" in columns:
                return {"type": "bar", "x": "month", "series": ["total_revenue"]}
        if "customer_name" in columns and plan.metric in ("total_revenue", "order_count", "avg_order_value", "repeat_orders"):
            y_col = "total_revenue" if plan.metric == "total_revenue" else ("avg_order_value" if plan.metric == "avg_order_value" else "order_count")
            if y_col in columns:
                return {"type": "horizontal_bar", "x": "customer_name", "series": [y_col]}
        if "region" in columns and "total_revenue" in columns:
            return {"type": "horizontal_bar", "x": "region", "series": ["total_revenue"]}
        if "status" in columns and ("order_count" in columns or "payment_count" in columns):
            y_col = "order_count" if "order_count" in columns else "payment_count"
            return {"type": "horizontal_bar", "x": "status", "series": [y_col]}
        return None
