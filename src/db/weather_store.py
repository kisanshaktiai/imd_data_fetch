"""
src/db/weather_store.py
Supabase-backed weather data storage layer.

Features:
- UPSERT logic via Supabase .upsert()
- Composite unique key deduplication
- Batch inserts (configurable batch size)
- Transaction safety via try/except + rollback awareness
- Incremental update support
- Sync log management
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Type, TypeVar

from pydantic import BaseModel
from supabase import Client, create_client

from src.models.weather import (
    CurrentWeather,
    ForecastWeather,
    HourlyWeather,
    RainfallData,
    SyncLog,
    WeatherAlert,
)
from src.utils.exceptions import BatchInsertError, UpsertError
from src.utils.logger import TimedOperation, get_logger

logger = get_logger("weather_store")

T = TypeVar("T", bound=BaseModel)

# ---------------------------------------------------------------------------
# Table → unique conflict columns mapping
# ---------------------------------------------------------------------------

TABLE_UPSERT_CONFIG: Dict[str, Dict[str, Any]] = {
    "weather_current": {
        "on_conflict": "district_id,observed_at",
        "ignore_duplicates": False,  # update on conflict
    },
    "weather_forecast": {
        "on_conflict": "district_id,forecast_for",
        "ignore_duplicates": False,
    },
    "weather_hourly": {
        "on_conflict": "district_id,observed_at,hour",
        "ignore_duplicates": False,
    },
    "rainfall_data": {
        "on_conflict": "district_id,period_type,period_start",
        "ignore_duplicates": False,
    },
    "weather_alerts": {
        "on_conflict": "alert_id",
        "ignore_duplicates": False,
    },
}


# ---------------------------------------------------------------------------
# Row serialization
# ---------------------------------------------------------------------------

def _model_to_row(model: BaseModel) -> Dict[str, Any]:
    """
    Convert a Pydantic model to a dict suitable for Supabase insertion.
    - Excludes raw_payload (large, stored separately if needed)
    - Converts datetimes to ISO strings
    - Adds UUID primary key
    - Converts lists to arrays
    """
    row = model.model_dump(
        exclude={"raw_payload"},
        exclude_none=False,
        mode="json",
    )

    # Ensure UUID primary key
    if "id" not in row or row["id"] is None:
        row["id"] = str(uuid.uuid4())

    # Ensure all datetime objects are ISO strings (Supabase expects strings)
    for k, v in list(row.items()):
        if isinstance(v, datetime):
            row[k] = v.isoformat()
        elif isinstance(v, list) and all(isinstance(i, str) for i in v):
            pass  # arrays of strings are fine
        elif v is None:
            pass  # keep nulls

    return row


# ---------------------------------------------------------------------------
# Main store class
# ---------------------------------------------------------------------------

class WeatherStore:
    """
    Handles all Supabase storage operations for weather data.
    Stateless — create one instance per pipeline run.
    """

    def __init__(
        self,
        supabase_url: str,
        supabase_service_key: str,
        batch_size: int = 500,
        dry_run: bool = False,
    ):
        self._client: Client = create_client(supabase_url, supabase_service_key)
        self._batch_size = batch_size
        self._dry_run = dry_run

        if dry_run:
            logger.warning("WeatherStore running in DRY RUN mode — no DB writes will occur")

    # ------------------------------------------------------------------
    # Generic upsert batch
    # ------------------------------------------------------------------

    def upsert_batch(
        self,
        table: str,
        rows: List[Dict[str, Any]],
        on_conflict: str,
    ) -> Tuple[int, int]:
        """
        Upsert a list of row dicts into `table`.
        Returns (inserted_count, failed_count).
        """
        if not rows:
            return 0, 0

        inserted = 0
        failed = 0
        config = TABLE_UPSERT_CONFIG.get(table, {"on_conflict": on_conflict})

        for i in range(0, len(rows), self._batch_size):
            batch = rows[i: i + self._batch_size]
            batch_num = i // self._batch_size + 1
            total_batches = (len(rows) + self._batch_size - 1) // self._batch_size

            with TimedOperation(
                f"Upsert {table} batch {batch_num}/{total_batches}",
                logger,
                table=table,
                batch_size=len(batch),
            ):
                if self._dry_run:
                    logger.debug("DRY RUN: would upsert", table=table, count=len(batch))
                    inserted += len(batch)
                    continue

                try:
                    result = (
                        self._client.table(table)
                        .upsert(batch, on_conflict=config["on_conflict"])
                        .execute()
                    )
                    # Supabase returns the upserted rows
                    batch_inserted = len(result.data) if result.data else len(batch)
                    inserted += batch_inserted
                    logger.debug(
                        "Batch upserted",
                        table=table,
                        count=batch_inserted,
                        batch=batch_num,
                    )
                except Exception as exc:
                    failed += len(batch)
                    logger.error(
                        "Batch upsert failed",
                        table=table,
                        batch=batch_num,
                        error=str(exc),
                        exc_info=True,
                    )

        return inserted, failed

    # ------------------------------------------------------------------
    # Typed public methods
    # ------------------------------------------------------------------

    def store_current_weather(self, records: List[CurrentWeather]) -> Tuple[int, int]:
        rows = [_model_to_row(r) for r in records]
        return self.upsert_batch("weather_current", rows, "district_id,observed_at")

    def store_forecast(self, records: List[ForecastWeather]) -> Tuple[int, int]:
        rows = [_model_to_row(r) for r in records]
        return self.upsert_batch("weather_forecast", rows, "district_id,forecast_for")

    def store_hourly(self, records: List[HourlyWeather]) -> Tuple[int, int]:
        rows = [_model_to_row(r) for r in records]
        return self.upsert_batch("weather_hourly", rows, "district_id,observed_at,hour")

    def store_rainfall(self, records: List[RainfallData]) -> Tuple[int, int]:
        rows = [_model_to_row(r) for r in records]
        return self.upsert_batch("rainfall_data", rows, "district_id,period_type,period_start")

    def store_alerts(self, records: List[WeatherAlert]) -> Tuple[int, int]:
        rows = [_model_to_row(r) for r in records]
        return self.upsert_batch("weather_alerts", rows, "alert_id")

    # ------------------------------------------------------------------
    # Sync log management
    # ------------------------------------------------------------------

    def create_sync_log(self, run_id: str, github_run_number: Optional[str] = None) -> str:
        """Insert a 'running' sync log entry at pipeline start. Returns log row id."""
        log_id = str(uuid.uuid4())
        row = {
            "id": log_id,
            "run_id": run_id,
            "github_run_number": github_run_number,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "status": "running",
            "districts_processed": 0,
            "records_fetched": 0,
            "records_inserted": 0,
            "records_updated": 0,
            "records_skipped": 0,
            "records_failed": 0,
            "api_calls_made": 0,
            "api_calls_failed": 0,
        }
        if not self._dry_run:
            try:
                self._client.table("weather_sync_logs").insert(row).execute()
            except Exception as exc:
                logger.warning("Could not create sync log entry", error=str(exc))
        return log_id

    def update_sync_log(self, log_id: str, updates: Dict[str, Any]) -> None:
        """Update sync log with current pipeline stats."""
        if self._dry_run:
            return
        try:
            self._client.table("weather_sync_logs").update(updates).eq("id", log_id).execute()
        except Exception as exc:
            logger.warning("Could not update sync log", log_id=log_id, error=str(exc))

    def finalize_sync_log(self, log_id: str, sync_log: SyncLog) -> None:
        """Write final sync log entry."""
        updates = {
            "finished_at": datetime.now(timezone.utc).isoformat(),
            "status": sync_log.status,
            "districts_processed": sync_log.districts_processed,
            "records_fetched": sync_log.records_fetched,
            "records_inserted": sync_log.records_inserted,
            "records_updated": sync_log.records_updated,
            "records_skipped": sync_log.records_skipped,
            "records_failed": sync_log.records_failed,
            "api_calls_made": sync_log.api_calls_made,
            "api_calls_failed": sync_log.api_calls_failed,
            "duration_seconds": sync_log.duration_seconds,
            "error_summary": sync_log.error_summary,
            "warnings": sync_log.warnings,
        }
        self.update_sync_log(log_id, updates)

    # ------------------------------------------------------------------
    # Deduplication check (optional pre-flight)
    # ------------------------------------------------------------------

    def check_existing(
        self,
        table: str,
        district_id: str,
        observed_at: datetime,
    ) -> bool:
        """
        Returns True if a record already exists for this district+timestamp.
        Used for selective skip logic in incremental mode.
        """
        try:
            result = (
                self._client.table(table)
                .select("id")
                .eq("district_id", district_id)
                .eq("observed_at", observed_at.isoformat())
                .limit(1)
                .execute()
            )
            return len(result.data) > 0
        except Exception as exc:
            logger.warning("Could not check existing record", error=str(exc))
            return False
