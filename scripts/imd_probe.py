#!/usr/bin/env python3
"""Read-only diagnostic probe for official IMD API endpoints.

This script performs GET requests only. It does not access Supabase or write data.
Authentication is configurable because IMD's public API reference does not specify
the API-key header name/token format for every account.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from typing import Any
from urllib.parse import urljoin

import requests

DEFAULT_BASE_URL = "https://api.imd.gov.in/api/v1"
DEFAULT_ENDPOINTS = (
    "current_wx",
    "cityforecast_mapping",
    "aws_data_mapping",
    "districtnowcast",
    "districtwarning",
    "districtrainfall",
)
IP_CHECK_URL = "https://api.imd.gov.in/public/ip.php"


def build_headers(api_key: str, header_name: str, prefix: str = "", user_id: str = "") -> dict[str, str]:
    headers = {"Accept": "application/json", "User-Agent": "KisanShaktiAI-IMD-Probe/1.0"}
    if api_key:
        headers[header_name] = f"{prefix}{api_key}"
    if user_id:
        headers["X-User-ID"] = user_id
    return headers


def build_params(endpoint: str, station_id: str = "", state_id: str = "", district_id: str = "") -> dict[str, str]:
    params: dict[str, str] = {}
    if station_id and endpoint in {"current_wx", "cityforecast", "cityforecastloc", "aws_data"}:
        params["id"] = station_id
    if state_id and endpoint == "aws_data":
        params["sid"] = state_id
    if district_id and endpoint in {"districtnowcast", "districtwarning", "districtrainfall"}:
        params["id"] = district_id
    return params


def record_count(payload: Any) -> int | None:
    if isinstance(payload, list):
        return len(payload)
    if isinstance(payload, dict):
        for key in ("data", "Data", "records", "result"):
            value = payload.get(key)
            if isinstance(value, list):
                return len(value)
            if isinstance(value, dict):
                return len(value)
        if payload:
            return 1
        return 0
    return None


def is_error_payload(payload: Any) -> bool:
    if not isinstance(payload, dict):
        return False
    if payload.get("status") is False:
        return True
    return any(key in payload for key in ("error", "errors"))


def safe_preview(payload: Any, limit: int = 2500) -> str:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    return rendered if len(rendered) <= limit else rendered[:limit] + "\n... [preview truncated]"


def detect_public_ip(timeout: int) -> str:
    # Use a separate unauthenticated session. Never send the IMD key to this endpoint.
    try:
        with requests.Session() as ip_session:
            response = ip_session.get(IP_CHECK_URL, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            return str(payload.get("public_ip", "unknown"))
    except (requests.RequestException, ValueError, AttributeError):
        return "unavailable"


def probe_endpoint(
    session: requests.Session,
    base_url: str,
    endpoint: str,
    params: dict[str, str],
    timeout: int,
) -> tuple[int, Any]:
    url = urljoin(base_url.rstrip("/") + "/", endpoint.lstrip("/"))
    response = session.get(url, params=params, timeout=timeout)
    try:
        payload: Any = response.json()
    except ValueError:
        payload = response.text[:1000]
    return response.status_code, payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only IMD API connectivity and data probe")
    parser.add_argument("--endpoint", action="append", dest="endpoints", help="API path without /api/v1/. Repeatable.")
    parser.add_argument("--station-id", default=os.getenv("IMD_PROBE_STATION_ID", ""))
    parser.add_argument("--state-id", default=os.getenv("IMD_PROBE_STATE_ID", ""))
    parser.add_argument("--district-id", default=os.getenv("IMD_PROBE_DISTRICT_ID", ""))
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--base-url", default=os.getenv("IMD_API_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--auth-header", default=os.getenv("IMD_API_AUTH_HEADER", "X-API-Key"))
    parser.add_argument("--auth-prefix", default=os.getenv("IMD_API_AUTH_PREFIX", ""))
    parser.add_argument("--no-ip-check", action="store_true")
    args = parser.parse_args()

    api_key = os.getenv("IMD_API_KEY", "")
    if not api_key:
        api_key = getpass.getpass("IMD API key (input hidden): ").strip()
    if not api_key:
        print("ERROR: IMD_API_KEY was not supplied.", file=sys.stderr)
        return 2

    if not args.auth_header.strip():
        print("ERROR: --auth-header cannot be empty.", file=sys.stderr)
        return 2

    session = requests.Session()
    session.headers.update(build_headers(
        api_key=api_key,
        header_name=args.auth_header.strip(),
        prefix=args.auth_prefix,
        user_id=os.getenv("IMD_API_USER_ID", ""),
    ))

    if not args.no_ip_check:
        print(f"Outbound public IP reported by IMD: {detect_public_ip(args.timeout)}")

    endpoints = args.endpoints or list(DEFAULT_ENDPOINTS)
    failures = 0
    successes = 0

    for endpoint in endpoints:
        params = build_params(endpoint, args.station_id, args.state_id, args.district_id)
        print(f"\n=== GET {endpoint} params={params or '{}'} ===")
        try:
            status, payload = probe_endpoint(session, args.base_url, endpoint, params, args.timeout)
            print(f"HTTP status: {status}")
            if status == 200 and not is_error_payload(payload):
                count = record_count(payload)
                print(f"Payload record/object count: {count if count is not None else 'unknown'}")
                print(safe_preview(payload))
                successes += 1
            elif status == 200:
                print("HTTP 200 but response is an API error/unsuccessful payload; not counted as data.")
                print(safe_preview(payload, 1000))
                failures += 1
            elif status == 401:
                print("AUTHENTICATION FAILURE: IMD did not accept the supplied credential/header.")
                print(safe_preview(payload, 1000))
                failures += 1
            elif status == 403:
                print("FORBIDDEN: check IMD IP authorization, API entitlement, and account permissions.")
                print(safe_preview(payload, 1000))
                failures += 1
            else:
                print(safe_preview(payload, 1000))
                failures += 1
        except requests.RequestException as exc:
            print(f"NETWORK ERROR: {type(exc).__name__}: {exc}")
            failures += 1

    print(f"\nRESULT: {successes} endpoint(s) returned HTTP 200; {failures} failed.")
    session.close()
    return 0 if successes else 1


if __name__ == "__main__":
    raise SystemExit(main())
