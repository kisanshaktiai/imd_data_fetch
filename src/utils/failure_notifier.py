"""
src/utils/failure_notifier.py
Called by GitHub Actions on pipeline failure.
Updates sync log and can be extended to post to Slack / PagerDuty / SNS.
"""

from __future__ import annotations

import argparse
import os
from datetime import datetime, timezone

from supabase import create_client


def notify_failure(run_id: str) -> None:
    url = os.environ.get("SUPABASE_URL", "")
    key = os.environ.get("SUPABASE_SERVICE_KEY", "")

    if not url or not key:
        print("Cannot send failure notification: missing Supabase credentials")
        return

    client = create_client(url, key)

    # Mark log as failed if still 'running'
    try:
        client.table("weather_sync_logs").update(
            {
                "status": "failed",
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "error_summary": "Pipeline crashed — see GitHub Actions logs",
            }
        ).eq("run_id", run_id).eq("status", "running").execute()
        print(f"✅ Sync log updated to 'failed' for run_id={run_id}")
    except Exception as exc:
        print(f"Could not update sync log: {exc}")

    # Extend here: post to Slack webhook, PagerDuty, AWS SNS, etc.
    # slack_webhook = os.environ.get("SLACK_WEBHOOK_URL")
    # if slack_webhook:
    #     import requests
    #     requests.post(slack_webhook, json={"text": f"⚠️ IMD Weather Sync FAILED — run {run_id}"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-id", required=True)
    args = parser.parse_args()
    notify_failure(args.run_id)
