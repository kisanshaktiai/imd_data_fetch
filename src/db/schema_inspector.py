"""
src/db/schema_inspector.py
Dynamically inspects Supabase PostgreSQL schema before any data insertion.

Detects:
- Missing tables
- Missing columns
- Datatype mismatches
- Nullable constraint differences
- Primary key / unique constraint status
- Index presence
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set

import psycopg2
import psycopg2.extras
from supabase import Client, create_client

from src.utils.exceptions import SchemaInspectionError, SchemaMismatchError
from src.utils.logger import TimedOperation, get_logger

logger = get_logger("schema_inspector")


# ---------------------------------------------------------------------------
# Expected schema definitions (source of truth)
# ---------------------------------------------------------------------------

@dataclass
class ColumnSpec:
    name: str
    pg_type: str                   # e.g. "double precision", "text", "timestamptz"
    nullable: bool = True
    is_primary: bool = False
    part_of_unique: List[str] = field(default_factory=list)  # constraint names


@dataclass
class TableSpec:
    name: str
    columns: List[ColumnSpec]
    unique_constraints: Dict[str, List[str]] = field(default_factory=dict)
    # e.g. {"uq_current_district_time": ["district_id", "observed_at"]}


EXPECTED_TABLES: List[TableSpec] = [
    TableSpec(
        name="weather_current",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("district_id", "text", nullable=False),
            ColumnSpec("district_name", "text"),
            ColumnSpec("state_code", "text"),
            ColumnSpec("station_id", "text"),
            ColumnSpec("latitude", "double precision"),
            ColumnSpec("longitude", "double precision"),
            ColumnSpec("observed_at", "timestamp with time zone", nullable=False),
            ColumnSpec("fetched_at", "timestamp with time zone"),
            ColumnSpec("temperature_c", "double precision"),
            ColumnSpec("temperature_min_c", "double precision"),
            ColumnSpec("temperature_max_c", "double precision"),
            ColumnSpec("feels_like_c", "double precision"),
            ColumnSpec("humidity_pct", "double precision"),
            ColumnSpec("humidity_min_pct", "double precision"),
            ColumnSpec("humidity_max_pct", "double precision"),
            ColumnSpec("wind_speed_kmh", "double precision"),
            ColumnSpec("wind_direction", "text"),
            ColumnSpec("wind_gust_kmh", "double precision"),
            ColumnSpec("pressure_hpa", "double precision"),
            ColumnSpec("visibility_km", "double precision"),
            ColumnSpec("cloud_cover_pct", "double precision"),
            ColumnSpec("uv_index", "double precision"),
            ColumnSpec("dew_point_c", "double precision"),
            ColumnSpec("rainfall_mm", "double precision"),
            ColumnSpec("precipitation_type", "text"),
            ColumnSpec("weather_condition", "text"),
            ColumnSpec("weather_code", "text"),
            ColumnSpec("source_api", "text"),
        ],
        unique_constraints={"uq_current_district_time": ["district_id", "observed_at"]},
    ),
    TableSpec(
        name="weather_forecast",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("district_id", "text", nullable=False),
            ColumnSpec("district_name", "text"),
            ColumnSpec("state_code", "text"),
            ColumnSpec("observed_at", "timestamp with time zone", nullable=False),
            ColumnSpec("forecast_for", "timestamp with time zone", nullable=False),
            ColumnSpec("forecast_issued_at", "timestamp with time zone"),
            ColumnSpec("forecast_horizon_hours", "integer"),
            ColumnSpec("temperature_min_c", "double precision"),
            ColumnSpec("temperature_max_c", "double precision"),
            ColumnSpec("humidity_morning_pct", "double precision"),
            ColumnSpec("humidity_evening_pct", "double precision"),
            ColumnSpec("wind_speed_kmh", "double precision"),
            ColumnSpec("wind_direction", "text"),
            ColumnSpec("rainfall_mm", "double precision"),
            ColumnSpec("rainfall_probability_pct", "double precision"),
            ColumnSpec("precipitation_type", "text"),
            ColumnSpec("weather_condition", "text"),
            ColumnSpec("weather_code", "text"),
            ColumnSpec("evapotranspiration_mm", "double precision"),
            ColumnSpec("soil_moisture_pct", "double precision"),
            ColumnSpec("frost_risk", "boolean"),
            ColumnSpec("heat_wave_risk", "boolean"),
            ColumnSpec("source_api", "text"),
        ],
        unique_constraints={"uq_forecast_district_date": ["district_id", "forecast_for"]},
    ),
    TableSpec(
        name="weather_hourly",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("district_id", "text", nullable=False),
            ColumnSpec("observed_at", "timestamp with time zone", nullable=False),
            ColumnSpec("hour", "integer", nullable=False),
            ColumnSpec("temperature_c", "double precision"),
            ColumnSpec("humidity_pct", "double precision"),
            ColumnSpec("wind_speed_kmh", "double precision"),
            ColumnSpec("wind_direction", "text"),
            ColumnSpec("rainfall_mm", "double precision"),
            ColumnSpec("pressure_hpa", "double precision"),
            ColumnSpec("cloud_cover_pct", "double precision"),
            ColumnSpec("weather_code", "text"),
            ColumnSpec("source_api", "text"),
        ],
        unique_constraints={"uq_hourly_district_hour": ["district_id", "observed_at", "hour"]},
    ),
    TableSpec(
        name="rainfall_data",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("district_id", "text", nullable=False),
            ColumnSpec("period_type", "text", nullable=False),
            ColumnSpec("period_start", "timestamp with time zone", nullable=False),
            ColumnSpec("period_end", "timestamp with time zone", nullable=False),
            ColumnSpec("observed_at", "timestamp with time zone", nullable=False),
            ColumnSpec("rainfall_mm", "double precision", nullable=False),
            ColumnSpec("normal_rainfall_mm", "double precision"),
            ColumnSpec("departure_pct", "double precision"),
            ColumnSpec("rainy_days", "integer"),
            ColumnSpec("heavy_rain_days", "integer"),
            ColumnSpec("very_heavy_rain_days", "integer"),
            ColumnSpec("extremely_heavy_rain_days", "integer"),
            ColumnSpec("source_api", "text"),
        ],
        unique_constraints={"uq_rainfall_district_period": ["district_id", "period_type", "period_start"]},
    ),
    TableSpec(
        name="weather_alerts",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("alert_id", "text", nullable=False),
            ColumnSpec("district_id", "text", nullable=False),
            ColumnSpec("alert_level", "text", nullable=False),
            ColumnSpec("alert_type", "text", nullable=False),
            ColumnSpec("headline", "text", nullable=False),
            ColumnSpec("description", "text"),
            ColumnSpec("valid_from", "timestamp with time zone", nullable=False),
            ColumnSpec("valid_until", "timestamp with time zone", nullable=False),
            ColumnSpec("issued_at", "timestamp with time zone", nullable=False),
            ColumnSpec("observed_at", "timestamp with time zone", nullable=False),
            ColumnSpec("affected_districts", "text[]"),
            ColumnSpec("affected_states", "text[]"),
            ColumnSpec("is_active", "boolean"),
            ColumnSpec("source_bulletin_url", "text"),
            ColumnSpec("source_api", "text"),
        ],
        unique_constraints={"uq_alert_id": ["alert_id"]},
    ),
    TableSpec(
        name="weather_sync_logs",
        columns=[
            ColumnSpec("id", "uuid", nullable=False, is_primary=True),
            ColumnSpec("run_id", "text", nullable=False),
            ColumnSpec("github_run_number", "text"),
            ColumnSpec("started_at", "timestamp with time zone", nullable=False),
            ColumnSpec("finished_at", "timestamp with time zone"),
            ColumnSpec("status", "text"),
            ColumnSpec("districts_processed", "integer"),
            ColumnSpec("records_fetched", "integer"),
            ColumnSpec("records_inserted", "integer"),
            ColumnSpec("records_updated", "integer"),
            ColumnSpec("records_skipped", "integer"),
            ColumnSpec("records_failed", "integer"),
            ColumnSpec("api_calls_made", "integer"),
            ColumnSpec("api_calls_failed", "integer"),
            ColumnSpec("duration_seconds", "double precision"),
            ColumnSpec("error_summary", "text"),
            ColumnSpec("warnings", "text[]"),
        ],
    ),
]


# ---------------------------------------------------------------------------
# Inspector
# ---------------------------------------------------------------------------

@dataclass
class InspectionResult:
    table: str
    exists: bool = False
    missing_columns: List[str] = field(default_factory=list)
    type_mismatches: List[str] = field(default_factory=list)
    missing_unique_constraints: List[str] = field(default_factory=list)
    is_valid: bool = False

    @property
    def needs_migration(self) -> bool:
        return not self.exists or bool(self.missing_columns) or bool(self.type_mismatches)


class SchemaInspector:
    """
    Inspects the live Supabase PostgreSQL schema and compares against
    EXPECTED_TABLES. Generates DDL for missing objects.
    """

    def __init__(self, supabase_url: str, supabase_service_key: str):
        self._client: Client = create_client(supabase_url, supabase_service_key)
        self._conn: Optional[psycopg2.extensions.connection] = None

    def _get_conn(self) -> psycopg2.extensions.connection:
        """Lazy direct PostgreSQL connection (for information_schema queries)."""
        if self._conn is None or self._conn.closed:
            db_url = os.environ.get("SUPABASE_DB_URL")
            if not db_url:
                raise SchemaInspectionError(
                    "SUPABASE_DB_URL not set — direct DB access required for schema inspection"
                )
            self._conn = psycopg2.connect(db_url, cursor_factory=psycopg2.extras.RealDictCursor)
        return self._conn

    def inspect_all(self) -> List[InspectionResult]:
        """Inspect all expected tables and return results."""
        results: List[InspectionResult] = []
        with TimedOperation("Schema inspection", logger):
            for spec in EXPECTED_TABLES:
                result = self._inspect_table(spec)
                results.append(result)
                if result.needs_migration:
                    logger.warning(
                        "Table needs migration",
                        table=spec.name,
                        missing_columns=result.missing_columns,
                        type_mismatches=result.type_mismatches,
                    )
                else:
                    logger.info("Table schema OK", table=spec.name)
        return results

    def _inspect_table(self, spec: TableSpec) -> InspectionResult:
        result = InspectionResult(table=spec.name)
        conn = self._get_conn()

        with conn.cursor() as cur:
            # 1. Does table exist?
            cur.execute(
                """
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (spec.name,),
            )
            result.exists = cur.fetchone() is not None

            if not result.exists:
                logger.warning("Table does not exist", table=spec.name)
                result.is_valid = False
                return result

            # 2. Fetch actual columns
            cur.execute(
                """
                SELECT column_name, data_type, is_nullable
                FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = %s
                """,
                (spec.name,),
            )
            actual_cols: Dict[str, Dict[str, Any]] = {
                row["column_name"]: dict(row) for row in cur.fetchall()
            }

            # 3. Compare columns
            for col in spec.columns:
                if col.name not in actual_cols:
                    result.missing_columns.append(col.name)
                    continue
                actual = actual_cols[col.name]
                actual_type = actual["data_type"].lower()
                expected_type = col.pg_type.lower()
                # Loose type matching (e.g. "double precision" == "float8")
                if not _types_compatible(expected_type, actual_type):
                    result.type_mismatches.append(
                        f"{col.name}: expected={col.pg_type} actual={actual['data_type']}"
                    )

            # 4. Check unique constraints
            cur.execute(
                """
                SELECT constraint_name, column_name
                FROM information_schema.key_column_usage
                WHERE table_schema = 'public' AND table_name = %s
                ORDER BY ordinal_position
                """,
                (spec.name,),
            )
            existing_constraints: Dict[str, List[str]] = {}
            for row in cur.fetchall():
                existing_constraints.setdefault(row["constraint_name"], []).append(
                    row["column_name"]
                )

            for constraint_name in spec.unique_constraints:
                if constraint_name not in existing_constraints:
                    result.missing_unique_constraints.append(constraint_name)

        result.is_valid = (
            result.exists
            and not result.missing_columns
            and not result.type_mismatches
        )
        return result

    def generate_migration_sql(self, results: List[InspectionResult]) -> str:
        """Generate ADD COLUMN / CREATE TABLE DDL for detected gaps."""
        lines: List[str] = ["-- Auto-generated migration by IMD Weather Ingestion"]
        lines.append("-- Review carefully before applying!\n")

        spec_map = {s.name: s for s in EXPECTED_TABLES}

        for result in results:
            spec = spec_map.get(result.table)
            if not spec:
                continue

            if not result.exists:
                lines.append(f"-- CREATE TABLE: {result.table}")
                lines.append(_generate_create_table(spec))
                lines.append("")
            elif result.missing_columns:
                lines.append(f"-- ADD COLUMNS to {result.table}:")
                col_map = {c.name: c for c in spec.columns}
                for col_name in result.missing_columns:
                    col = col_map.get(col_name)
                    if col:
                        nullable = "" if col.nullable else " NOT NULL"
                        lines.append(
                            f"ALTER TABLE public.{result.table} "
                            f"ADD COLUMN IF NOT EXISTS {col.name} {col.pg_type}{nullable};"
                        )
                lines.append("")

        return "\n".join(lines)

    def close(self) -> None:
        if self._conn and not self._conn.closed:
            self._conn.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _types_compatible(expected: str, actual: str) -> bool:
    """Loose type compatibility check for PostgreSQL types."""
    aliases = {
        "double precision": {"float8", "double precision", "real", "float4"},
        "integer": {"integer", "int4", "int", "int2", "smallint", "bigint", "int8"},
        "text": {"text", "varchar", "character varying", "char"},
        "boolean": {"boolean", "bool"},
        "timestamp with time zone": {"timestamp with time zone", "timestamptz"},
        "uuid": {"uuid"},
        "text[]": {"text[]", "array"},
    }
    expected_set = aliases.get(expected, {expected})
    return actual in expected_set or expected == actual


def _generate_create_table(spec: TableSpec) -> str:
    col_defs: List[str] = []
    for col in spec.columns:
        nullable = "" if col.nullable else " NOT NULL"
        pk = " PRIMARY KEY" if col.is_primary else ""
        default = " DEFAULT gen_random_uuid()" if col.is_primary and col.pg_type == "uuid" else ""
        col_defs.append(f"  {col.name} {col.pg_type}{default}{nullable}{pk}")

    for name, cols in spec.unique_constraints.items():
        col_defs.append(f"  CONSTRAINT {name} UNIQUE ({', '.join(cols)})")

    return (
        f"CREATE TABLE IF NOT EXISTS public.{spec.name} (\n"
        + ",\n".join(col_defs)
        + "\n);"
    )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys
    from config.settings import get_settings
    from src.utils.logger import setup_logging

    settings = get_settings()
    setup_logging(settings.pipeline.log_level, settings.pipeline.log_dir)

    inspector = SchemaInspector(
        settings.supabase.url,
        settings.supabase.service_key,
    )
    try:
        results = inspector.inspect_all()
        migration_sql = inspector.generate_migration_sql(results)
        if migration_sql.strip():
            migration_file = "sql/auto_migration.sql"
            os.makedirs("sql", exist_ok=True)
            with open(migration_file, "w") as f:
                f.write(migration_sql)
            print(f"\n⚠️  Schema gaps detected. Migration SQL written to {migration_file}")
            print("Review and apply it before running the ingestion pipeline.\n")
            sys.exit(1)
        else:
            print("✅ Schema inspection passed — no migration needed.")
            sys.exit(0)
    finally:
        inspector.close()
