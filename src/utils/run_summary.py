"""
src/utils/run_summary.py
Prints a human-readable pipeline run summary to stdout (captured by GitHub Actions).
"""

from __future__ import annotations

import argparse
import os
import sys

from supabase import create_client


def print_summary(run_id: str) -> None:
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")

    if not url or not key:
        print("⚠️  Cannot fetch summary: SUPABASE_URL or SUPABASE_SERVICE_KEY not set")
        return

    client = create_client(url, key)
    try:
        result = (
            client.table("weather_sync_logs")
            .select("*")
            .eq("run_id", run_id)
            .limit(1)
            .execute()
        )
        if not result.data:
            print(f"No sync log found for run_id={run_id}")
            return

        log = result.data[0]
        status_icon = {"success": "✅", "partial": "⚠️", "failed": "❌", "running": "🔄"}.get(
            log.get("status", ""), "❓"
        )

        print("\n" + "=" * 60)
        print(f"  IMD WEATHER SYNC — RUN SUMMARY")
        print("=" * 60)
        print(f"  Run ID       : {log.get('run_id')}")
        print(f"  GH Run #     : {log.get('github_run_number', 'N/A')}")
        print(f"  Status       : {status_icon} {log.get('status', 'unknown').upper()}")
        print(f"  Duration     : {log.get('duration_seconds', 0):.1f}s")
        print(f"  Districts    : {log.get('districts_processed', 0)}")
        print(f"  Records fetched   : {log.get('records_fetched', 0)}")
        print(f"  Records inserted  : {log.get('records_inserted', 0)}")
        print(f"  Records failed    : {log.get('records_failed', 0)}")
        print(f"  API calls made    : {log.get('api_calls_made', 0)}")
        print(f"  API calls failed  : {log.get('api_calls_failed', 0)}")
        if log.get("error_summary"):
            print(f"\n  ❌ ERROR: {log['error_summary']}")
        if log.get("warnings"):
            print(f"\n  ⚠️  WARNINGS:")
            for w in log["warnings"]:
                print(f"     • {w}")
        print("=" * 60 + "\n")

    except Exception as exc:
        print(f"Could not fetch run summary: {exc}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    print_summary(args.run_id)
