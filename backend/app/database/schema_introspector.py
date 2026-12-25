from __future__ import annotations

from datetime import datetime, timezone

from app.core.config import Settings
from app.database.connection import open_readonly_postgres, open_readonly_sqlite
from app.database.seed_demo import COLUMN_DESCRIPTIONS, TABLE_DESCRIPTIONS
from app.models.response import ColumnMeta, SchemaResponse, TableMeta


class SchemaIntrospector:
    """Discovers allowlisted tables, columns, keys, relationships, and sensitive markers."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cached: SchemaResponse | None = None

    def get_schema(self, refresh: bool = False) -> SchemaResponse:
        if self._cached is None or refresh:
            if self.settings.db_backend == "postgres":
                self._cached = self._introspect_postgres()
            else:
                self._cached = self._introspect_sqlite()
        return self._cached

    def get_allowed_map(self, refresh: bool = False) -> dict[str, set[str]]:
        """Map table_name -> set of NON-sensitive allowlisted column names."""
        schema = self.get_schema(refresh=refresh)
        return {
            t.name.lower(): {c.name.lower() for c in t.columns if not c.sensitive}
            for t in schema.tables
        }

    def get_all_table_columns(self, refresh: bool = False) -> dict[str, set[str]]:
        schema = self.get_schema(refresh=refresh)
        return {
            t.name.lower(): {c.name.lower() for c in t.columns}
            for t in schema.tables
        }

    def render_prompt_context(self) -> str:
        """Render prompt-safe schema context (sensitive columns explicitly omitted)."""
        schema = self.get_schema()
        lines = [
            f"Database dialect: {'PostgreSQL' if schema.db_backend == 'postgres' else 'SQLite (PostgreSQL-compatible demo mirror)'}",
            "Approved tables (sensitive PII columns are intentionally omitted):",
        ]
        for table in schema.tables:
            lines.append(f"\nTable: {table.name} — {table.description}")
            for col in table.columns:
                if col.sensitive:
                    continue
                flags = []
                if col.is_primary_key:
                    flags.append("PK")
                if col.is_foreign_key and col.references:
                    flags.append(f"FK -> {col.references}")
                flag_str = f" [{', '.join(flags)}]" if flags else ""
                sample_str = f" | values: {', '.join(col.sample_values)}" if col.sample_values else ""
                lines.append(f"  - {col.name} ({col.data_type}){flag_str}: {col.description}{sample_str}")
        if schema.relationships:
            lines.append("\nRelationships:")
            for rel in schema.relationships:
                lines.append(f"  - {rel}")
        return "\n".join(lines)

    def _introspect_sqlite(self) -> SchemaResponse:
        approved_tables = set(self.settings.approved_tables)
        sensitive_cols = self.settings.sensitive_columns
        tables: list[TableMeta] = []
        relationships: list[str] = []

        # Introspection reads metadata without authorizer blocking PRAGMAs
        with open_readonly_sqlite(self.settings, apply_authorizer=False) as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()

            for row in rows:
                tname = str(row["name"]).lower()
                if tname not in approved_tables:
                    continue

                fks: dict[str, str] = {}
                for fk in conn.execute(f'PRAGMA foreign_key_list("{tname}")').fetchall():
                    src_col = str(fk["from"]).lower()
                    ref_tbl = str(fk["table"]).lower()
                    ref_col = str(fk["to"]).lower()
                    fks[src_col] = f"{ref_tbl}.{ref_col}"
                    relationships.append(f"{tname}.{src_col} -> {ref_tbl}.{ref_col} (N:1)")

                cols: list[ColumnMeta] = []
                for col in conn.execute(f'PRAGMA table_info("{tname}")').fetchall():
                    cname = str(col["name"]).lower()
                    is_sensitive = f"{tname}.{cname}" in sensitive_cols
                    samples: list[str] = []
                    if not is_sensitive and cname in ("status", "region", "payment_method", "currency"):
                        vals = conn.execute(
                            f'SELECT DISTINCT "{cname}" AS v FROM "{tname}" WHERE "{cname}" IS NOT NULL ORDER BY v LIMIT 8'
                        ).fetchall()
                        samples = [str(v["v"]) for v in vals]

                    cols.append(
                        ColumnMeta(
                            name=cname,
                            data_type=str(col["type"] or "TEXT"),
                            description=COLUMN_DESCRIPTIONS.get(tname, {}).get(cname, ""),
                            is_primary_key=bool(col["pk"]),
                            is_foreign_key=cname in fks,
                            references=fks.get(cname),
                            sensitive=is_sensitive,
                            sample_values=samples,
                        )
                    )

                count_row = conn.execute(f'SELECT COUNT(*) AS cnt FROM "{tname}"').fetchone()
                tables.append(
                    TableMeta(
                        name=tname,
                        schema_name="main",
                        description=TABLE_DESCRIPTIONS.get(tname, ""),
                        row_count=int(count_row["cnt"]) if count_row else None,
                        columns=cols,
                    )
                )

        return SchemaResponse(
            db_backend="sqlite",
            is_demo_data=True,
            approved_schemas=["main"],
            tables=tables,
            relationships=relationships,
            last_refreshed_at=datetime.now(timezone.utc).isoformat(),
        )

    def _introspect_postgres(self) -> SchemaResponse:
        approved_schemas = set(self.settings.approved_schemas)
        approved_tables = set(self.settings.approved_tables)
        sensitive_cols = self.settings.sensitive_columns
        tables: list[TableMeta] = []
        relationships: list[str] = []

        with open_readonly_postgres(self.settings) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT table_schema, table_name
                    FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE'
                      AND table_schema = ANY(%s)
                    ORDER BY table_schema, table_name
                    """,
                    (list(approved_schemas),),
                )
                tbl_rows = cur.fetchall()

                for trow in tbl_rows:
                    sname = str(trow["table_schema"]).lower()
                    tname = str(trow["table_name"]).lower()
                    if tname not in approved_tables:
                        continue

                    cur.execute(
                        """
                        SELECT kcu.column_name
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                        WHERE tc.constraint_type = 'PRIMARY KEY'
                          AND tc.table_schema = %s AND tc.table_name = %s
                        """,
                        (sname, tname),
                    )
                    pks = {str(r["column_name"]).lower() for r in cur.fetchall()}

                    cur.execute(
                        """
                        SELECT kcu.column_name, ccu.table_name AS ref_table, ccu.column_name AS ref_column
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name
                         AND tc.table_schema = kcu.table_schema
                        JOIN information_schema.constraint_column_usage ccu
                          ON tc.constraint_name = ccu.constraint_name
                         AND tc.table_schema = ccu.table_schema
                        WHERE tc.constraint_type = 'FOREIGN KEY'
                          AND tc.table_schema = %s AND tc.table_name = %s
                        """,
                        (sname, tname),
                    )
                    fks: dict[str, str] = {}
                    for r in cur.fetchall():
                        sc = str(r["column_name"]).lower()
                        ref = f"{str(r['ref_table']).lower()}.{str(r['ref_column']).lower()}"
                        fks[sc] = ref
                        relationships.append(f"{tname}.{sc} -> {ref} (N:1)")

                    cur.execute(
                        """
                        SELECT column_name, data_type
                        FROM information_schema.columns
                        WHERE table_schema = %s AND table_name = %s
                        ORDER BY ordinal_position
                        """,
                        (sname, tname),
                    )
                    cols: list[ColumnMeta] = []
                    for r in cur.fetchall():
                        cname = str(r["column_name"]).lower()
                        is_sensitive = f"{tname}.{cname}" in sensitive_cols
                        cols.append(
                            ColumnMeta(
                                name=cname,
                                data_type=str(r["data_type"]),
                                description=COLUMN_DESCRIPTIONS.get(tname, {}).get(cname, ""),
                                is_primary_key=cname in pks,
                                is_foreign_key=cname in fks,
                                references=fks.get(cname),
                                sensitive=is_sensitive,
                            )
                        )

                    tables.append(
                        TableMeta(
                            name=tname,
                            schema_name=sname,
                            description=TABLE_DESCRIPTIONS.get(tname, ""),
                            columns=cols,
                        )
                    )

        return SchemaResponse(
            db_backend="postgres",
            is_demo_data=False,
            approved_schemas=sorted(approved_schemas),
            tables=tables,
            relationships=relationships,
            last_refreshed_at=datetime.now(timezone.utc).isoformat(),
        )
