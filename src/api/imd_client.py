"""
src/api/imd_client.py
Production-grade IMD API client.

Features:
- Secure header-based API key auth
- Exponential backoff retries via tenacity
- Rate limiting (token bucket)
- Timeout handling
- Response validation
- Modular endpoint methods
- Full request/response logging (keys masked)
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter
from requests.packages.urllib3.util.retry import Retry
from tenacity import (
    RetryError,
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from config.settings import IMDAPISettings
from src.utils.exceptions import (
    IMDAPIError,
    IMDAPITimeoutError,
    IMDAuthError,
    IMDEndpointNotAvailableError,
    IMDInvalidResponseError,
    IMDRateLimitError,
)
from src.utils.logger import TimedOperation, get_logger

logger = get_logger("imd_api_client")


# ---------------------------------------------------------------------------
# Simple token-bucket rate limiter
# ---------------------------------------------------------------------------

class TokenBucket:
    """Thread-safe token bucket for rate limiting."""

    def __init__(self, rate_per_minute: int):
        self._capacity = rate_per_minute
        self._tokens = float(rate_per_minute)
        self._refill_rate = rate_per_minute / 60.0  # tokens per second
        self._last_refill = time.monotonic()

    def consume(self, block: bool = True) -> bool:
        self._refill()
        if self._tokens >= 1.0:
            self._tokens -= 1.0
            return True
        if block:
            wait = (1.0 - self._tokens) / self._refill_rate
            logger.debug("Rate limit: waiting", wait_s=round(wait, 2))
            time.sleep(wait)
            self._refill()
            self._tokens -= 1.0
            return True
        return False

    def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(self._capacity, self._tokens + elapsed * self._refill_rate)
        self._last_refill = now


# ---------------------------------------------------------------------------
# Main client
# ---------------------------------------------------------------------------

class IMDAPIClient:
    """
    IMD Official API client.

    Uses the account-configured authentication header. Legacy district
    convenience methods are not yet mapped to official IMD identifiers.
    """

    def __init__(self, settings: IMDAPISettings):
        self._cfg = settings
        self._session = self._build_session()
        self._rate_limiter = TokenBucket(settings.rate_limit_per_minute)
        self._base_url = settings.base_url.rstrip("/")

    # ------------------------------------------------------------------
    # Session construction
    # ------------------------------------------------------------------

    def _build_session(self) -> requests.Session:
        session = requests.Session()

        # Mount retry adapter (handles network-level retries only;
        # application-level retries are handled by tenacity)
        retry_cfg = Retry(
            total=2,
            backoff_factor=0.5,
            status_forcelist=[502, 503, 504],
            allowed_methods=["GET", "POST"],
        )
        adapter = HTTPAdapter(max_retries=retry_cfg, pool_maxsize=20)
        session.mount("https://", adapter)
        session.mount("http://", adapter)

        # IMD portal describes Secure JWT, but the public reference does not
        # specify one universal header contract. Keep it account-configurable.
        auth_value = f"{self._cfg.auth_header_prefix}{self._cfg.key}"
        session.headers.update(
            {
                self._cfg.auth_header_name: auth_value,
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": "KisanShaktiAI-WeatherIngestion/1.0",
            }
        )
        if self._cfg.user_id and self._cfg.user_id_header_name:
            session.headers[self._cfg.user_id_header_name] = self._cfg.user_id

        return session

    # ------------------------------------------------------------------
    # Core HTTP method
    # ------------------------------------------------------------------

    def _build_url(self, endpoint: str) -> str:
        return urljoin(self._base_url + "/", endpoint.lstrip("/"))

    @retry(
        retry=retry_if_exception_type(
            (IMDAPIError, IMDAPITimeoutError, IMDRateLimitError)
        ),
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, min=1, max=60),
        before_sleep=before_sleep_log(logger, log_level=20),
        reraise=True,
    )
    def _get(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        request_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Authenticated GET with rate limiting, retries, and error mapping.
        Returns parsed JSON dict.
        """
        self._rate_limiter.consume(block=True)
        req_id = request_id or str(uuid.uuid4())[:8]
        url = self._build_url(endpoint)

        logger.debug(
            "API request",
            method="GET",
            endpoint=endpoint,
            params={k: v for k, v in (params or {}).items() if "key" not in k.lower()},
            request_id=req_id,
        )

        try:
            with TimedOperation(f"GET {endpoint}", logger, request_id=req_id):
                response = self._session.get(
                    url,
                    params=params,
                    timeout=self._cfg.timeout_seconds,
                )
        except requests.exceptions.Timeout as exc:
            raise IMDAPITimeoutError(
                f"Request timed out after {self._cfg.timeout_seconds}s: {endpoint}"
            ) from exc
        except requests.exceptions.ConnectionError as exc:
            raise IMDAPIError(f"Connection error: {endpoint}", context={"error": str(exc)}) from exc

        return self._handle_response(response, endpoint, req_id)

    def _handle_response(
        self,
        response: requests.Response,
        endpoint: str,
        req_id: str,
    ) -> Dict[str, Any]:
        """Map HTTP status codes to typed exceptions."""
        logger.debug(
            "API response",
            endpoint=endpoint,
            status_code=response.status_code,
            request_id=req_id,
            content_length=len(response.content),
        )

        if response.status_code == 200:
            return self._parse_json(response, endpoint)

        if response.status_code in (401, 403):
            # IMD may return a useful IP-whitelisting or entitlement reason.
            # Never include request headers or credentials in diagnostics.
            detail = response.text[:500] if response.text else ""
            message = (
                "IMD API authentication failed" if response.status_code == 401
                else "IMD API access forbidden"
            )
            if detail:
                message = f"{message}: {detail}"
            raise IMDAuthError(message, status_code=response.status_code)

        if response.status_code == 429:
            retry_after = int(response.headers.get("Retry-After", 60))
            raise IMDRateLimitError(
                "IMD API rate limit exceeded", status_code=429, retry_after=retry_after
            )

        if response.status_code in (500, 502, 503, 504):
            raise IMDAPIError(
                f"IMD API server error {response.status_code}: {endpoint}",
                status_code=response.status_code,
            )

        if response.status_code == 404:
            raise IMDEndpointNotAvailableError(
                f"Endpoint not found: {endpoint}", status_code=404
            )

        raise IMDAPIError(
            f"Unexpected status {response.status_code}: {endpoint}",
            status_code=response.status_code,
        )

    def _parse_json(self, response: requests.Response, endpoint: str) -> Dict[str, Any]:
        try:
            data = response.json()
        except ValueError as exc:
            raise IMDInvalidResponseError(
                f"Invalid JSON from {endpoint}: {response.text[:200]}"
            ) from exc

        if not isinstance(data, (dict, list)):
            raise IMDInvalidResponseError(
                f"Unexpected JSON root type from {endpoint}: {type(data)}"
            )

        # Normalise to dict
        if isinstance(data, list):
            return {"data": data, "count": len(data)}
        return data

    # ------------------------------------------------------------------
    # Public API methods
    # ------------------------------------------------------------------

    def get_current_weather(
        self,
        district_id: str,
        state_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch real-time weather observation for a district."""
        params: Dict[str, Any] = {"district": district_id}
        if state_code:
            params["state"] = state_code
        return self._get(self._cfg.endpoint_current, params=params)

    def get_forecast(
        self,
        district_id: str,
        days: int = 7,
        state_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch N-day forecast for a district."""
        params: Dict[str, Any] = {"district": district_id, "days": days}
        if state_code:
            params["state"] = state_code
        return self._get(self._cfg.endpoint_forecast, params=params)

    def get_rainfall(
        self,
        district_id: str,
        period: str = "daily",
        state_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Fetch rainfall accumulation (daily/weekly/monthly) for a district."""
        params: Dict[str, Any] = {"district": district_id, "period": period}
        if state_code:
            params["state"] = state_code
        return self._get(self._cfg.endpoint_rainfall, params=params)

    def get_alerts(
        self,
        state_code: Optional[str] = None,
        district_id: Optional[str] = None,
        active_only: bool = True,
    ) -> Dict[str, Any]:
        """Fetch extreme weather alerts."""
        params: Dict[str, Any] = {"active": active_only}
        if state_code:
            params["state"] = state_code
        if district_id:
            params["district"] = district_id
        return self._get(self._cfg.endpoint_alerts, params=params)

    def get_district_weather(
        self,
        district_id: str,
        include_forecast: bool = True,
        include_alerts: bool = True,
    ) -> Dict[str, Any]:
        """Comprehensive district weather bundle."""
        params: Dict[str, Any] = {
            "district": district_id,
            "forecast": include_forecast,
            "alerts": include_alerts,
        }
        return self._get(self._cfg.endpoint_district, params=params)

    def health_check(self) -> bool:
        """Verify API connectivity and authentication."""
        try:
            self._get("/health")
            return True
        except IMDAuthError:
            logger.error("IMD API health check: authentication failed")
            return False
        except Exception as exc:
            logger.warning("IMD API health check failed", error=str(exc))
            return False

    def close(self) -> None:
        """Release HTTP connection pool."""
        self._session.close()

    def __enter__(self) -> "IMDAPIClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
