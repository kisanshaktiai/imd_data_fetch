"""
src/pipeline/ingestion_runner.py
Main orchestrator for the IMD weather ingestion pipeline.

Flow:
1. Load config & setup logging
2. Create sync log in DB
3. Fetch district list
4. For each district (concurrent):
   a. Fetch current weather
   b. Fetch forecast
   c. Fetch rainfall
   d. Fetch alerts
5. Validate & transform each response
6. Batch-upsert to Supabase
7. Finalize sync log
8. Generate summary
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from config.settings import get_settings
from src.api.imd_client import IMDAPIClient
from src.api.response_transformer import (
    transform_alerts,
    transform_current_weather,
    transform_forecast_list,
    transform_rainfall,
)
from src.db.weather_store import WeatherStore
from src.models.weather import SyncLog
from src.utils.exceptions import (
    IMDAPIError,
    IMDAuthError,
    PartialPipelineError,
    PipelineConfigError,
)
from src.utils.logger import TimedOperation, setup_logging, get_logger

logger = get_logger("ingestion_runner")


# ---------------------------------------------------------------------------
# District registry (replace with DB lookup or IMD API in production)
# ---------------------------------------------------------------------------

INDIA_DISTRICTS: List[Dict[str, str]] = [
    {"district_id": "MH001", "district_name": "Mumbai", "state_code": "MH"},
    {"district_id": "MH002", "district_name": "Pune", "state_code": "MH"},
    {"district_id": "MH003", "district_name": "Nashik", "state_code": "MH"},
    {"district_id": "MH004", "district_name": "Aurangabad", "state_code": "MH"},
    {"district_id": "MH005", "district_name": "Kolhapur", "state_code": "MH"},
    {"district_id": "KA001", "district_name": "Bengaluru", "state_code": "KA"},
    {"district_id": "KA002", "district_name": "Mysuru", "state_code": "KA"},
    {"district_id": "AP001", "district_name": "Visakhapatnam", "state_code": "AP"},
    {"district_id": "TN001", "district_name": "Chennai", "state_code": "TN"},
    {"district_id": "GJ001", "district_name": "Ahmedabad", "state_code": "GJ"},
    {"district_id": "MP001", "district_name": "Bhopal", "state_code": "MP"},
    {"district_id": "UP001", "district_name": "Lucknow", "state_code": "UP"},
    {"district_id": "RJ001", "district_name": "Jaipur", "state_code": "RJ"},
    {"district_id": "PB001", "district_name": "Amritsar", "state_code": "PB"},
    {"district_id": "HR001", "district_name": "Gurugram", "state_code": "HR"},
    # Add all 766 districts for production
]


# ---------------------------------------------------------------------------
# Per-district processing result
# ---------------------------------------------------------------------------

@dataclass
class DistrictResult:
    district_id: str
    success: bool = True
    records_fetched: int = 0
    records_stored: int = 0
    records_failed: int = 0
    api_calls: int = 0
    api_failures: int = 0
    errors: List[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Core pipeline
# ---------------------------------------------------------------------------

class IMDIngestionPipeline:

    def __init__(self, run_id: str):
        self._settings = get_settings()
        self._run_id = run_id
        self._sync_log = SyncLog(
            run_id=run_id,
            github_run_number=self._settings.pipeline.github_run_number,
            started_at=datetime.now(timezone.utc),
        )
        self._log_id: Optional[str] = None

        self._api_client = IMDAPIClient(self._settings.imd)
        self._store = WeatherStore(
            supabase_url=self._settings.supabase.url,
            supabase_service_key=self._settings.supabase.service_key,
            batch_size=self._settings.pipeline.batch_size,
            dry_run=self._settings.pipeline.dry_run,
        )

    def run(self) -> None:
        start = time.perf_counter()

        # Create sync log
        self._log_id = self._store.create_sync_log(
            self._run_id,
            self._settings.pipeline.github_run_number,
        )

        try:
            # API health check
            logger.info("Checking IMD API connectivity...")
            if not self._api_client.health_check():
                logger.warning("IMD API health check failed — proceeding anyway")

            # Determine districts to process
            districts = self._resolve_districts()
            logger.info("Districts to process", count=len(districts))

            # Process concurrently
            results = self._process_districts_concurrent(districts)

            # Aggregate stats
            self._aggregate_results(results)
            self._sync_log.status = (
                "success" if all(r.success for r in results) else "partial"
            )

        except IMDAuthError as exc:
            logger.critical("Fatal: IMD API authentication failed", error=str(exc))
            self._sync_log.status = "failed"
            self._sync_log.error_summary = str(exc)
            raise SystemExit(1)

        except Exception as exc:
            logger.error("Unexpected pipeline error", error=str(exc), exc_info=True)
            self._sync_log.status = "failed"
            self._sync_log.error_summary = str(exc)
            raise

        finally:
            self._sync_log.duration_seconds = round(time.perf_counter() - start, 2)
            self._store.finalize_sync_log(self._log_id, self._sync_log)
            self._api_client.close()

            logger.info(
                "Pipeline complete",
                status=self._sync_log.status,
                districts=self._sync_log.districts_processed,
                inserted=self._sync_log.records_inserted,
                failed=self._sync_log.records_failed,
                duration_s=self._sync_log.duration_seconds,
            )

    def _resolve_districts(self) -> List[Dict[str, str]]:
        """Return list of districts to process, respecting filter."""
        if self._settings.pipeline.district_ids:
            return [
                d for d in INDIA_DISTRICTS
                if d["district_id"] in self._settings.pipeline.district_ids
            ]
        return INDIA_DISTRICTS

    def _process_districts_concurrent(
        self, districts: List[Dict[str, str]]
    ) -> List[DistrictResult]:
        results: List[DistrictResult] = []
        max_workers = self._settings.pipeline.max_workers

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {
                executor.submit(self._process_single_district, d): d
                for d in districts
            }
            for future in as_completed(future_map):
                district = future_map[future]
                try:
                    result = future.result()
                except Exception as exc:
                    logger.error(
                        "District processing crashed",
                        district_id=district["district_id"],
                        error=str(exc),
                        exc_info=True,
                    )
                    result = DistrictResult(
                        district_id=district["district_id"],
                        success=False,
                        errors=[str(exc)],
                    )
                results.append(result)

        return results

    def _process_single_district(self, district: Dict[str, str]) -> DistrictResult:
        district_id = district["district_id"]
        state_code = district.get("state_code")
        result = DistrictResult(district_id=district_id)

        logger.info("Processing district", district_id=district_id)

        # --- Current weather ---
        try:
            raw = self._api_client.get_current_weather(district_id, state_code)
            result.api_calls += 1
            result.records_fetched += 1

            model, err = transform_current_weather(raw, district_id)
            if model:
                ins, fail = self._store.store_current_weather([model])
                result.records_stored += ins
                result.records_failed += fail
            elif err:
                result.errors.append(f"current:{err}")
                result.records_failed += 1

        except IMDAPIError as exc:
            result.api_failures += 1
            result.errors.append(f"current_api:{exc}")
            logger.warning("Current weather fetch failed", district_id=district_id, error=str(exc))

        # --- Forecast ---
        try:
            raw = self._api_client.get_forecast(district_id, days=7, state_code=state_code)
            result.api_calls += 1
            forecast_list = raw.get("data", [raw] if raw else [])
            result.records_fetched += len(forecast_list)

            models, errors = transform_forecast_list(forecast_list, district_id)
            if models:
                ins, fail = self._store.store_forecast(models)
                result.records_stored += ins
                result.records_failed += fail
            result.errors.extend([f"forecast:{e}" for e in errors])

        except IMDAPIError as exc:
            result.api_failures += 1
            result.errors.append(f"forecast_api:{exc}")
            logger.warning("Forecast fetch failed", district_id=district_id, error=str(exc))

        # --- Rainfall ---
        try:
            raw = self._api_client.get_rainfall(district_id, period="daily", state_code=state_code)
            result.api_calls += 1
            result.records_fetched += 1

            model, err = transform_rainfall(raw, district_id, period="daily")
            if model:
                ins, fail = self._store.store_rainfall([model])
                result.records_stored += ins
                result.records_failed += fail
            elif err:
                result.errors.append(f"rainfall:{err}")

        except IMDAPIError as exc:
            result.api_failures += 1
            result.errors.append(f"rainfall_api:{exc}")
            logger.warning("Rainfall fetch failed", district_id=district_id, error=str(exc))

        # --- Alerts ---
        try:
            raw = self._api_client.get_alerts(
                state_code=state_code, district_id=district_id
            )
            result.api_calls += 1
            alert_list = raw.get("data", [])
            if alert_list:
                result.records_fetched += len(alert_list)
                models, errors = transform_alerts(alert_list)
                if models:
                    ins, fail = self._store.store_alerts(models)
                    result.records_stored += ins
                    result.records_failed += fail
                result.errors.extend([f"alert:{e}" for e in errors])

        except IMDAPIError as exc:
            result.api_failures += 1
            result.errors.append(f"alerts_api:{exc}")
            logger.warning("Alerts fetch failed", district_id=district_id, error=str(exc))

        result.success = result.api_failures == 0 and result.records_failed == 0
        return result

    def _aggregate_results(self, results: List[DistrictResult]) -> None:
        self._sync_log.districts_processed = len(results)
        self._sync_log.records_fetched = sum(r.records_fetched for r in results)
        self._sync_log.records_inserted = sum(r.records_stored for r in results)
        self._sync_log.records_failed = sum(r.records_failed for r in results)
        self._sync_log.api_calls_made = sum(r.api_calls for r in results)
        self._sync_log.api_calls_failed = sum(r.api_failures for r in results)

        failed_districts = [r.district_id for r in results if not r.success]
        if failed_districts:
            self._sync_log.warnings.append(
                f"Failed districts: {', '.join(failed_districts[:10])}"
                + (f" (+{len(failed_districts)-10} more)" if len(failed_districts) > 10 else "")
            )


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="IMD Weather Ingestion Pipeline")
    parser.add_argument("--run-id", default=str(uuid.uuid4()), help="Pipeline run ID")
    parser.add_argument("--log-level", default="INFO", help="Log level")
    args = parser.parse_args()

    settings = get_settings()
    setup_logging(
        level=args.log_level,
        log_dir=settings.pipeline.log_dir,
        run_id=args.run_id,
    )

    logger.info(
        "IMD Weather Ingestion Pipeline starting",
        run_id=args.run_id,
        dry_run=settings.pipeline.dry_run,
        force_full_sync=settings.pipeline.force_full_sync,
    )

    pipeline = IMDIngestionPipeline(run_id=args.run_id)
    pipeline.run()


if __name__ == "__main__":
    main()
