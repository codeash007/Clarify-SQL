# ClarifySQL — Text-to-SQL with a Clarification Engine

A natural-language analytics assistant that **asks the right question before it writes SQL**.

Built from the project PRD (v1.0): instead of guessing when a business question is ambiguous (for example, *"Show me our lost customers"* or *"Who are our best customers?"*), ClarifySQL detects missing definitions, time periods, thresholds, or baselines, asks a concise plain-English clarification question, constructs a validated Pydantic `QueryPlan`, generates parameterized read-only SQL, validates the SQL AST with `sqlglot`, executes it under read-only controls with row caps and timeouts, and returns an explainable answer with full query provenance.

---

## Key Features

- **Clarification-first state machine** (`RECEIVED → ANALYSING → NEEDS_CLARIFICATION → WAITING_FOR_USER → READY → GENERATING_SQL → VALIDATING_SQL → EXECUTING → ANSWERED / UNSUPPORTED / BLOCKED / FAILED`).
- **Multi-turn clarification cards** with selectable options, custom text input, and **"Use default"** button.
- **Explicit reliability checklist** instead of fake model confidence percentages (`required_fields_resolved`, `schema_references_grounded`, `business_definitions_known`, `sql_validation_passed`, `result_plausible`).
- **Defense-in-depth read-only SQL security**:
  - `sqlglot` AST parser blocks writes/DDL (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `TRUNCATE`, `GRANT`, `REVOKE`, `PRAGMA`), multiple statements, unsafe functions (`pg_sleep`, `pg_read_file`, etc.), and system tables (`information_schema`, `sqlite_master`).
  - Column-level allowlist blocks restricted PII (`customers.email`) and `SELECT *` on tables containing sensitive columns.
  - Automatic `LIMIT` injection/clamping (default max 100 rows).
  - SQLite demo mirror opens with `mode=ro`, `PRAGMA query_only = ON`, progress-handler timeout, and a `sqlite3` authorizer callback.
  - PostgreSQL schema and dedicated read-only role script included in `backend/db/`.
- **Multi-provider LLM adapter** (`mock`, `gemini`, `openai`, `groq`). Runs offline at zero cost with the built-in deterministic `mock` provider; switch to live providers by adding keys to `.env`.
- **PostgreSQL + SQLite demo database**: Works immediately with synthetic demo data (`customers`, `orders`, `payments`) and switches to PostgreSQL automatically when `DATABASE_URL` is set.
- **Governance & Transparency UI**: Schema Explorer (with PII locks), toggleable Business Definitions (`lost_customer`, `new_customer`, `revenue`, `repeat_customer`, `best_customer`), redacted Audit Log, SQL & parameter preview, SVG charts, responsive tables, and bounded CSV export.
- **Mode A vs Mode B toggle** in the top bar lets you compare `Clarify-first` vs `Direct` behavior live.

---

## Project Structure

```text
text_to_sql/
├── backend/
│   ├── app/
│   │   ├── main.py                      # FastAPI entrypoint
│   │   ├── api/routes.py                # REST endpoints
│   │   ├── core/                        # Config, secret/email redaction logging, security guards
│   │   ├── models/                      # Pydantic contracts (intent, clarification, query_plan, response)
│   │   ├── database/                    # Connection, read-only repo, schema introspector, synthetic seeder
│   │   ├── providers/                   # Provider adapter (mock, Gemini, OpenAI, Groq)
│   │   └── services/                    # Orchestrator, clarification engine, sqlglot validator, audit, date policy
│   ├── prompts/                         # Prompt templates for intent, clarification, SQL, and summary
│   ├── db/
│   │   ├── postgres_schema.sql          # PostgreSQL 16+ schema + comments + indexes
│   │   └── postgres_readonly_role.sql   # Dedicated analytics_ro role omitting customers.email
│   ├── tests/                           # Unit, AST security, read-only negative write, and E2E API tests
│   ├── eval/
│   │   ├── benchmark_questions.json     # 55-question benchmark (clear, ambiguous, unsupported, security)
│   │   └── run_benchmark.py             # Mode A (Direct) vs Mode B (Clarify-first) evaluator
│   └── requirements.txt
├── frontend/                            # React 19 + Vite web interface
├── docker-compose.yml                   # Optional local PostgreSQL 16 container
├── .env.example
└── README.md
```

---

## Quick Start (Zero Extra Installs)

### 1. Start the Backend API

```powershell
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

API health check: `http://127.0.0.1:8000/api/health`

### 2. Start the React Frontend

```powershell
cd frontend
npm run dev
```

Open **`http://localhost:5173`** in your browser.

---

## Connecting to Real PostgreSQL

1. Start PostgreSQL (or run `docker compose up -d` if Docker is available).
2. Apply `backend/db/postgres_schema.sql` and `backend/db/postgres_readonly_role.sql` (change the placeholder passwords first!).
3. Install the optional driver:
   ```powershell
   cd backend
   .\.venv\Scripts\pip.exe install "psycopg[binary]>=3.2.0"
   ```
4. Copy `.env.example` to `.env` and set:
   ```env
   DATABASE_URL=postgresql://analytics_ro:YOUR_PASSWORD@localhost:5432/company_analytics
   ```

## Enabling Live LLM Providers (Optional)

Set one of the following in `.env` and switch providers in the UI **Settings** modal (or set `LLM_PROVIDER`):

- **Gemini**: `LLM_PROVIDER=gemini` and `GEMINI_API_KEY=...`
- **OpenAI**: `LLM_PROVIDER=openai` and `OPENAI_API_KEY=...`
- **Groq**: `LLM_PROVIDER=groq` and `GROQ_API_KEY=...`

---

## Running Tests & Evaluation Benchmark

```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe eval/run_benchmark.py
```

---

## Suggested Demo Storyline (PRD Appendix C)

1. Ask **`"How many orders were placed last month?"`** → direct, safe SQL result.
2. Ask **`"Show me our lost customers."`** → Clarification Engine pauses and asks for the definition, inactivity window, and whether to exclude never-ordered accounts. Pick options (or click **Use default**), then expand **Inspect generated SQL** to show parameterized SQL and the reliability checklist.
3. Ask **`"Who are our best customers?"`** → asks which metric defines "best" (revenue vs orders vs repeat activity) and which period to use.
4. Ask **`"Which customers are most likely to leave next month?"`** → honestly reports that churn prediction is unsupported and suggests factual alternatives.
5. Open **Rules** (Business Definitions), toggle **Lost customer** to **Active**, and ask `"Show me our lost customers."` again → skips clarification automatically using the approved definition!

---

## Known Limitations

- The default local dataset (`backend/data/demo_analytics.sqlite`) is **synthetic demo data**, clearly labeled in the UI.
- The built-in `mock` provider uses deterministic pattern matching for offline testing; configure Gemini, OpenAI, or Groq for open-ended natural-language queries.
- Authentication, RBAC, and multi-tenancy are intentionally out of scope for the local MVP (PRD Section 15.4) and must be added before exposing real company data.
- Evaluation numbers produced by `eval/run_benchmark.py` reflect the local benchmark and configured provider only; they are not claims of universal production accuracy.
