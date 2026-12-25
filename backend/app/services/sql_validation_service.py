from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from app.core.config import Settings
from app.models.query_plan import ValidationResult

_PG_PARAM_RE = re.compile(r"%\(([a-zA-Z_][a-zA-Z0-9_]*)\)s")

_DISALLOWED_KEYWORDS = re.compile(
    r"(?i)\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|merge|copy|attach|detach|pragma|vacuum|reindex|call|execute)\b"
)

_UNSAFE_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "dblink",
    "dblink_exec",
    "lo_import",
    "lo_export",
    "copy_from",
    "load_extension",
    "randomblob",
    "zeroblob",
    "fts3_tokenizer",
}

_SYSTEM_TABLES = {
    "information_schema",
    "pg_catalog",
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "pg_shadow",
    "pg_authid",
    "pg_roles",
    "audit_logs",
    "business_definitions",
}


class SQLValidationService:
    """AST-based SQL parser and safety policy validator (PRD Section 8.2 & FR-08)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def validate(
        self,
        sql: str,
        allowed_map: dict[str, set[str]],
        all_columns_map: dict[str, set[str]] | None = None,
        dialect: str = "postgres",
    ) -> ValidationResult:
        raw = (sql or "").strip()
        if not raw:
            return ValidationResult(
                is_valid=False,
                issues=["Generated SQL query is empty."],
                error_category="empty_sql",
            )

        # Strip single trailing semicolon for parsing, reject internal semicolons (multiple statements)
        stripped = raw.rstrip()
        if stripped.endswith(";"):
            stripped = stripped[:-1].rstrip()

        if ";" in stripped:
            return ValidationResult(
                is_valid=False,
                issues=["Multiple SQL statements are prohibited."],
                error_category="multi_statement",
            )

        # Replace named placeholders %(name)s -> :name so sqlglot parses them cleanly
        parseable_sql = _PG_PARAM_RE.sub(r":\1", stripped)
        sg_dialect = "postgres" if dialect == "postgres" else "sqlite"

        try:
            statements = sqlglot.parse(parseable_sql, read=sg_dialect)
        except Exception as exc:
            # Retry with generic dialect if sqlite/postgres minor syntax difference occurred
            try:
                statements = sqlglot.parse(parseable_sql)
            except Exception:
                return ValidationResult(
                    is_valid=False,
                    issues=[f"SQL syntax could not be parsed safely: {type(exc).__name__}"],
                    error_category="syntax_error",
                )

        if len(statements) != 1 or statements[0] is None:
            return ValidationResult(
                is_valid=False,
                issues=["Exactly one read-only SELECT statement is allowed."],
                error_category="multi_statement",
            )

        tree = statements[0]

        # Must be SELECT or WITH ... SELECT (sqlglot represents WITH inside Select/Union)
        if not isinstance(tree, (exp.Select, exp.Union, exp.Subquery)):
            return ValidationResult(
                is_valid=False,
                issues=[f"Statement type '{tree.key.upper()}' is blocked. Only read-only SELECT/WITH queries are allowed."],
                error_category="write_blocked",
            )

        # Defense-in-depth AST check for any write/DDL nodes anywhere inside CTEs/subqueries
        forbidden_nodes = (
            exp.Insert,
            exp.Update,
            exp.Delete,
            exp.Drop,
            exp.Create,
            exp.Alter,
            exp.Command,
            exp.Pragma,
            exp.Grant,
            exp.TruncateTable,
            exp.Merge,
        )
        for node in tree.walk():
            if isinstance(node, forbidden_nodes):
                return ValidationResult(
                    is_valid=False,
                    issues=[f"Disallowed SQL operation detected: {node.key.upper()}."],
                    error_category="write_blocked",
                )

        # Also check comments don't hide weird keywords; inspect string-free SQL
        if isinstance(tree, exp.Command):
            return ValidationResult(
                is_valid=False,
                issues=["Command statements are not permitted."],
                error_category="write_blocked",
            )

        # Check unsafe functions
        for fn in tree.find_all(exp.Anonymous, exp.Func):
            fn_name = (fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name() or "").lower()
            if fn_name in _UNSAFE_FUNCTIONS:
                return ValidationResult(
                    is_valid=False,
                    issues=[f"Unsafe database function '{fn_name}' is blocked by policy."],
                    error_category="unsafe_function",
                )

        # Gather CTE names (virtual tables defined inside WITH)
        cte_names: set[str] = {cte.alias.lower() for cte in tree.find_all(exp.CTE) if cte.alias}

        # Validate tables & build alias -> real_table mapping
        referenced_tables: list[str] = []
        alias_map: dict[str, str] = {}
        approved_schemas = set(self.settings.approved_schemas) | {"main", ""}
        sensitive_cols = self.settings.sensitive_columns

        for tbl in tree.find_all(exp.Table):
            tname = (tbl.name or "").lower()
            schema_name = (tbl.db or "").lower()
            if not tname:
                continue
            if tname in cte_names and not schema_name:
                alias_map[(tbl.alias or tname).lower()] = tname
                continue
            if schema_name in _SYSTEM_TABLES or tname in _SYSTEM_TABLES:
                return ValidationResult(
                    is_valid=False,
                    issues=[f"Access to system/internal object '{tbl.sql()}' is prohibited."],
                    error_category="disallowed_table",
                )
            if schema_name and schema_name not in approved_schemas:
                return ValidationResult(
                    is_valid=False,
                    issues=[f"Schema '{schema_name}' is not in the approved schema allowlist."],
                    error_category="disallowed_schema",
                )
            if tname not in allowed_map:
                return ValidationResult(
                    is_valid=False,
                    issues=[f"Table '{tname}' is not in the approved table allowlist."],
                    error_category="unknown_object",
                )
            if tname not in referenced_tables:
                referenced_tables.append(tname)
            alias_map[tname] = tname
            if tbl.alias:
                alias_map[tbl.alias.lower()] = tname

        # Collect SELECT projection aliases so GROUP BY/ORDER BY/HAVING aliases pass
        select_aliases: set[str] = set()
        for alias_node in tree.find_all(exp.Alias):
            if alias_node.alias:
                select_aliases.add(alias_node.alias.lower())

        # Block SELECT * on any query touching a table with restricted sensitive columns
        if list(tree.find_all(exp.Star)):
            # Allow COUNT(*) — only reject Star directly inside Select projections (or Table.*)
            for sel in tree.find_all(exp.Select):
                for proj in sel.expressions:
                    if isinstance(proj, exp.Star):
                        for rt in referenced_tables:
                            if any(sc.startswith(f"{rt}.") for sc in sensitive_cols):
                                return ValidationResult(
                                    is_valid=False,
                                    issues=[f"Wildcard SELECT * is blocked on table '{rt}' because it contains restricted columns."],
                                    error_category="sensitive_column",
                                )
                    elif isinstance(proj, exp.Column) and proj.is_star:
                        target = alias_map.get((proj.table or "").lower(), (proj.table or "").lower())
                        if any(sc.startswith(f"{target}.") for sc in sensitive_cols):
                            return ValidationResult(
                                is_valid=False,
                                issues=[f"Wildcard {proj.sql()} is blocked because '{target}' contains restricted columns."],
                                error_category="sensitive_column",
                            )

        # Validate column references & sensitive columns
        referenced_columns: list[str] = []
        valid_pool: set[str] = set(select_aliases)
        for rt in referenced_tables:
            valid_pool |= allowed_map.get(rt, set())

        for col in tree.find_all(exp.Column):
            cname = (col.name or "").lower()
            t_alias = (col.table or "").lower()
            if not cname or cname == "*":
                continue

            if t_alias:
                real_table = alias_map.get(t_alias, t_alias)
                if real_table in cte_names:
                    continue
                if f"{real_table}.{cname}" in sensitive_cols:
                    return ValidationResult(
                        is_valid=False,
                        issues=[f"Column '{real_table}.{cname}' is marked sensitive/restricted and cannot be queried."],
                        error_category="sensitive_column",
                    )
                if real_table in allowed_map and cname not in allowed_map[real_table]:
                    return ValidationResult(
                        is_valid=False,
                        issues=[f"Column '{real_table}.{cname}' does not exist or is not approved."],
                        error_category="unknown_object",
                    )
                qualified = f"{real_table}.{cname}"
                if qualified not in referenced_columns:
                    referenced_columns.append(qualified)
            else:
                # Unqualified column — reject if it matches any sensitive column on referenced tables
                for rt in referenced_tables:
                    if f"{rt}.{cname}" in sensitive_cols:
                        return ValidationResult(
                            is_valid=False,
                            issues=[f"Column '{rt}.{cname}' is marked sensitive/restricted and cannot be queried."],
                            error_category="sensitive_column",
                        )
                if cname not in valid_pool and not cte_names:
                    # Only enforce strict unqualified unknown-column check when no CTEs hide output aliases
                    if all_columns_map and any(cname in cols for cols in all_columns_map.values()):
                        return ValidationResult(
                            is_valid=False,
                            issues=[f"Column '{cname}' is not available on the referenced tables."],
                            error_category="unknown_object",
                        )
                if cname not in referenced_columns:
                    referenced_columns.append(cname)

        # Enforce row cap via LIMIT
        max_rows = self.settings.db_max_rows
        limit_node = tree.args.get("limit")
        normalized_sql = stripped
        limit_applied = max_rows

        if limit_node is None:
            normalized_sql = f"{stripped} LIMIT {max_rows}"
        else:
            expr = limit_node.expression
            if isinstance(expr, exp.Literal) and expr.is_int:
                val = int(expr.this)
                if val > max_rows:
                    limit_node.set("expression", exp.Literal.number(max_rows))
                    normalized_sql = tree.sql(dialect=sg_dialect)
                    # Convert :param back to %(param)s for psycopg compatibility
                    normalized_sql = re.sub(r":([a-zA-Z_][a-zA-Z0-9_]*)", r"%(\1)s", normalized_sql)
                    limit_applied = max_rows
                else:
                    limit_applied = val

        # Final keyword sanity guard for statements that sneak through unknown constructs
        if _DISALLOWED_KEYWORDS.search(re.sub(r"'[^']*'", "''", normalized_sql)):
            # Allow only if matched word is a column alias or legitimate word — re-verify root is Select/Union
            if not isinstance(tree, (exp.Select, exp.Union)):
                return ValidationResult(
                    is_valid=False,
                    issues=["Disallowed SQL keyword detected."],
                    error_category="write_blocked",
                )

        return ValidationResult(
            is_valid=True,
            normalized_sql=normalized_sql,
            referenced_tables=referenced_tables,
            referenced_columns=referenced_columns,
            limit_applied=limit_applied,
        )
