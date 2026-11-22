"""Universal Multi-Cloud Database Manager & Terminal Inspector for Nemo DevOps."""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)


@dataclass
class ColumnInfo:
    name: str
    type: str
    nullable: bool
    default: str | None = None
    primary_key: bool = False


@dataclass
class TableSchema:
    name: str
    columns: list[ColumnInfo] = field(default_factory=list)
    primary_keys: list[str] = field(default_factory=list)
    foreign_keys: list[dict[str, Any]] = field(default_factory=list)
    indexes: list[dict[str, Any]] = field(default_factory=list)
    row_count_estimate: int | None = None


class UniversalDatabaseManager:
    """Universal terminal assistant for AWS RDS, Supabase, Postgres, SQLite, and MySQL."""

    def __init__(self, connection_string: str | None = None) -> None:
        self.raw_uri = connection_string or ""
        self._engine: Engine | None = None

    def _get_engine(self, uri: str | None = None) -> Engine:
        """Create or reuse SQLAlchemy engine with safe connection pooling."""
        target_uri = uri or self.raw_uri
        if not target_uri:
            raise ValueError("No database connection URI provided.")

        # Normalize postgres:// -> postgresql:// for SQLAlchemy compatibility
        if target_uri.startswith("postgres://"):
            target_uri = "postgresql://" + target_uri[len("postgres://"):]

        # Handle local sqlite path shortcut
        if target_uri.endswith(".db") or target_uri.endswith(".sqlite") or target_uri.endswith(".sqlite3"):
            if not target_uri.startswith("sqlite:"):
                target_uri = f"sqlite:///{Path(target_uri).resolve()}"

        return create_engine(target_uri, pool_pre_ping=True)

    def test_connection(self, uri: str | None = None) -> tuple[bool, str]:
        """Test database connectivity with a lightweight ping query."""
        try:
            engine = self._get_engine(uri)
            with engine.connect() as conn:
                res = conn.execute(text("SELECT 1"))
                val = res.scalar()
                if val == 1:
                    dialect_name = engine.dialect.name
                    return True, f"Successfully connected to {dialect_name} database."
            return False, "Database ping failed to return expected result."
        except Exception as exc:
            return False, f"Connection failed: {exc}"

    def inspect_tables(self, uri: str | None = None) -> list[str]:
        """List all accessible tables in the database."""
        engine = self._get_engine(uri)
        inspector = inspect(engine)
        return inspector.get_table_names()

    def inspect_schema(self, table_name: str | None = None, uri: str | None = None) -> list[TableSchema]:
        """Retrieve detailed schema (columns, types, PKs, FKs, indexes) for one or all tables."""
        engine = self._get_engine(uri)
        inspector = inspect(engine)
        all_tables = [table_name] if table_name else inspector.get_table_names()

        schemas: list[TableSchema] = []
        for t in all_tables:
            raw_cols = inspector.get_columns(t)
            pk_constraint = inspector.get_pk_constraint(t) or {}
            pks = pk_constraint.get("constrained_columns", [])
            fks = inspector.get_foreign_keys(t) or []
            indexes = inspector.get_indexes(t) or []

            columns = [
                ColumnInfo(
                    name=c["name"],
                    type=str(c["type"]),
                    nullable=bool(c.get("nullable", True)),
                    default=str(c.get("default")) if c.get("default") is not None else None,
                    primary_key=c["name"] in pks,
                )
                for c in raw_cols
            ]

            # Fast row count estimate
            row_count = None
            try:
                with engine.connect() as conn:
                    row_count = conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
            except Exception:
                pass

            schemas.append(
                TableSchema(
                    name=t,
                    columns=columns,
                    primary_keys=pks,
                    foreign_keys=[
                        {
                            "name": fk.get("name"),
                            "constrained_columns": fk.get("constrained_columns"),
                            "referred_table": fk.get("referred_table"),
                            "referred_columns": fk.get("referred_columns"),
                        }
                        for fk in fks
                    ],
                    indexes=[
                        {
                            "name": idx.get("name"),
                            "columns": idx.get("column_names"),
                            "unique": idx.get("unique", False),
                        }
                        for idx in indexes
                    ],
                    row_count_estimate=row_count,
                )
            )

        return schemas

    def execute_query(
        self,
        query: str,
        uri: str | None = None,
        limit: int = 50,
        allow_mutations: bool = False,
    ) -> dict[str, Any]:
        """Execute a SQL query safely, rejecting destructive writes unless allow_mutations is True."""
        clean_q = query.strip()
        is_destructive = bool(re.search(r"\b(DROP|TRUNCATE|DELETE|ALTER|UPDATE|INSERT)\b", clean_q, re.IGNORECASE))

        if is_destructive and not allow_mutations:
            return {
                "success": False,
                "error": "Destructive or mutating SQL statement blocked by Nemo safety guard. Use allow_mutations=True to override.",
                "columns": [],
                "rows": [],
            }

        # Automatically append limit if select and no limit present
        if clean_q.upper().startswith("SELECT") and "LIMIT" not in clean_q.upper() and limit > 0:
            clean_q = f"{clean_q.rstrip(';')} LIMIT {limit}"

        try:
            engine = self._get_engine(uri)
            with engine.connect() as conn:
                res = conn.execute(text(clean_q))
                if res.returns_rows:
                    columns = list(res.keys())
                    raw_rows = res.fetchall()
                    rows = [[str(v) if v is not None else "NULL" for v in row] for row in raw_rows]
                    return {
                        "success": True,
                        "columns": columns,
                        "rows": rows,
                        "total_rows": len(rows),
                        "query": clean_q,
                    }
                conn.commit()
                return {
                    "success": True,
                    "columns": ["status"],
                    "rows": [["Query executed successfully (no result set)"]],
                    "total_rows": 0,
                    "query": clean_q,
                }
        except Exception as exc:
            return {
                "success": False,
                "error": str(exc),
                "columns": [],
                "rows": [],
                "query": clean_q,
            }

    def check_schema_drift(
        self,
        project_dir: Path | str,
        uri: str | None = None,
    ) -> dict[str, Any]:
        """Analyze local ORM model definitions against the live database tables."""
        pdir = Path(project_dir).resolve()
        live_tables = set(self.inspect_tables(uri))

        # Look for model files
        model_files = list(pdir.glob("**/models.py")) + list(pdir.glob("**/schema.prisma"))
        found_models: set[str] = set()

        for mf in model_files:
            try:
                content = mf.read_text(encoding="utf-8")
                # Detect SQLAlchemy __tablename__
                t_matches = re.findall(r"__tablename__\s*=\s*['\"]([^'\"]+)['\"]", content)
                found_models.update(t_matches)
                # Detect Prisma model names
                p_matches = re.findall(r"model\s+([A-Za-z0-9_]+)\s+\{", content)
                found_models.update([p.lower() for p in p_matches])
            except Exception:
                pass

        missing_in_db = sorted(found_models - live_tables)
        extra_in_db = sorted(live_tables - found_models) if found_models else []

        return {
            "model_files_scanned": [str(m.relative_to(pdir)) for m in model_files],
            "declared_model_tables": sorted(found_models),
            "live_database_tables": sorted(live_tables),
            "missing_in_database": missing_in_db,
            "extra_in_database": extra_in_db,
            "has_drift": bool(missing_in_db),
        }
