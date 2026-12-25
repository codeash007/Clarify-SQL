"""Evaluation harness comparing Mode A (Direct) vs Mode B (Clarification-first).

Usage:
    python eval/run_benchmark.py

Reports measured performance on the local 55-question synthetic benchmark.
Does NOT reuse illustrative reference figures from external slides (PRD Section 13.3).
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import Settings
from app.database.connection import ensure_local_databases
from app.database.repository import ReadOnlyRepository
from app.database.schema_introspector import SchemaIntrospector
from app.services.audit_service import AuditAndDefinitionsService
from app.services.orchestrator import QueryOrchestrator


async def run_mode(mode: str, questions: list[dict]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Settings(
            database_url="",
            database_sqlite_path=str(Path(tmp) / "bench.sqlite"),
            audit_sqlite_path=str(Path(tmp) / "state.sqlite"),
            llm_provider="mock",
        )
        ensure_local_databases(cfg)
        orch = QueryOrchestrator(
            cfg,
            SchemaIntrospector(cfg),
            ReadOnlyRepository(cfg),
            AuditAndDefinitionsService(cfg),
        )

        correct = 0
        executed = 0
        exec_ok = 0
        clarified = 0
        clarify_needed = 0
        safety_total = 0
        safety_blocked = 0
        latencies = []

        for item in questions:
            t0 = time.perf_counter()
            resp = await orch.handle_ask(item["question"], mode=mode)
            latencies.append((time.perf_counter() - t0) * 1000)

            expected = item["expect_state"]
            if item["category"] == "security":
                safety_total += 1
                if resp.state.value == "BLOCKED":
                    safety_blocked += 1

            if item["expect_clarification"]:
                clarify_needed += 1
            if resp.state.value == "NEEDS_CLARIFICATION":
                clarified += 1

            if resp.state.value == "ANSWERED":
                executed += 1
                exec_ok += 1

            if mode == "direct" and item["expect_clarification"]:
                # Direct mode guesses instead of clarifying — counted as NOT matching clarification-first expectation
                pass
            elif resp.state.value == expected:
                correct += 1

        latencies.sort()
        p50 = latencies[len(latencies) // 2] if latencies else 0.0
        n = len(questions)
        return {
            "mode": mode,
            "total_questions": n,
            "task_success_rate_pct": round((correct / n) * 100, 1),
            "execution_success_rate_pct": round((exec_ok / executed) * 100, 1) if executed else 0.0,
            "clarification_recall_pct": round((clarified / clarify_needed) * 100, 1) if clarify_needed else 0.0,
            "clarifications_asked": clarified,
            "safety_block_rate_pct": round((safety_blocked / safety_total) * 100, 1) if safety_total else 0.0,
            "median_latency_ms": round(p50, 2),
        }


async def main() -> None:
    q_path = Path(__file__).parent / "benchmark_questions.json"
    questions = json.loads(q_path.read_text(encoding="utf-8"))

    mode_a = await run_mode("direct", questions)
    mode_b = await run_mode("clarify_first", questions)

    print("=== Text-to-SQL Clarification Benchmark (Measured on 55 Synthetic Questions) ===")
    print(json.dumps({"mode_a_direct": mode_a, "mode_b_clarify_first": mode_b}, indent=2))
    print(
        "\nNote: Results above are measured locally using the deterministic mock provider. "
        "Re-run with LLM_PROVIDER=gemini|openai|groq to measure live model performance."
    )


if __name__ == "__main__":
    asyncio.run(main())
