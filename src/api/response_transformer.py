"""
src/api/response_transformer.py
Transforms raw IMD API JSON into validated Pydantic model instances.

IMD API responses vary by endpoint and version. This module normalises
field names, handles missing/null values, and maps raw dicts to typed models.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from src.models.weather import (
    CurrentWeather,
    ForecastWeather,
    HourlyWeather,
    RainfallData,
    WeatherAlert,
    WeatherAlertLevel,
)
from src.utils.exceptions import WeatherValidationError
from src.utils.logger import get_logger

logger = get_logger("response_transformer")

# ---------------------------------------------------------------------------
# Field name aliases (IMD API → our canonical names)
# ---------------------------------------------------------------------------

_CURRENT_FIELD_MAP: Dict[str, str] = {
    "temp": "temperature_c",
    "temperature": "temperature_c",
    "temp_c": "temperature_c",
    "t": "temperature_c",
    "min_temp": "temperature_min_c",
    "max_temp": "temperature_max_c",
    "feels_like": "feels_like_c",
    "rh": "humidity_pct",
    "humidity": "humidity_pct",
    "wind_speed": "wind_speed_kmh",
    "ws": "wind_speed_kmh",
    "wind_dir": "wind_direction",
    "wd": "wind_direction",
    "gust": "wind_gust_kmh",
    "pressure": "pressure_hpa",
    "slp": "pressure_hpa",
    "visibility": "visibility_km",
    "cloud": "cloud_cover_pct",
    "rainfall": "rainfall_mm",
    "rain": "rainfall_mm",
    "rf": "rainfall_mm",
    "dew_point": "dew_point_c",
    "uv": "uv_index",
    "weather": "weather_condition",
    "condition": "weather_condition",
    "code": "weather_code",
}

_LOCATION_FIELD_MAP: Dict[str, str] = {
    "dist_code": "district_id",
    "district_code": "district_id",
    "dist_id": "district_id",
    "dist_name": "district_name",
    "district": "district_name",
    "state": "state_code",
    "stn_code": "station_id",
    "station": "station_id",
    "lat": "latitude",
    "lon": "longitude",
    "lng": "longitude",
}


def _remap(raw: Dict[str, Any], field_map: Dict[str, str]) -> Dict[str, Any]:
    """Apply field-name aliasing without overwriting already-canonical keys."""
    result = {}
    for k, v in raw.items():
        canonical = field_map.get(k.lower(), k.lower())
        if canonical not in result:
            result[canonical] = v
    return result


def _parse_datetime(value: Any) -> Optional[datetime]:
    """Best-effort datetime parser for IMD's various timestamp formats."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    if isinstance(value, str):
        # Try ISO first
        for fmt in (
            "%Y-%m-%dT%H:%M:%S%z",
            "%Y-%m-%dT%H:%M:%SZ",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d-%m-%Y %H:%M",
            "%d/%m/%Y %H:%M:%S",
            "%Y%m%d%H%M",
            "%Y-%m-%d",
            "%d-%m-%Y",
            "%d/%m/%Y",
        ):
            try:
                dt = datetime.strptime(value, fmt)
                if dt.tzinfo is None:
                    import pytz
                    dt = pytz.timezone("Asia/Kolkata").localize(dt).astimezone(timezone.utc)
                return dt
            except ValueError:
                continue
    logger.warning("Could not parse datetime", value=str(value)[:50])
    return None


def _safe_float(v: Any) -> Optional[float]:
    if v is None or str(v).strip() in ("", "-", "NA", "N/A", "null"):
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _safe_int(v: Any) -> Optional[int]:
    f = _safe_float(v)
    return int(f) if f is not None else None


# ---------------------------------------------------------------------------
# Current weather
# ---------------------------------------------------------------------------

def transform_current_weather(
    raw: Dict[str, Any],
    district_id: str,
) -> Tuple[Optional[CurrentWeather], Optional[str]]:
    """
    Transform raw IMD current-weather response dict into CurrentWeather.
    Returns (model, error_message). One of the two is always None.
    """
    try:
        mapped = _remap(raw, {**_CURRENT_FIELD_MAP, **_LOCATION_FIELD_MAP})

        # Ensure district_id is set (API sometimes omits it)
        mapped.setdefault("district_id", district_id)

        # Parse timestamp
        ts_raw = mapped.pop("obs_time", None) or mapped.pop("observed_at", None) or mapped.pop("date_time", None)
        mapped["observed_at"] = _parse_datetime(ts_raw) or datetime.now(timezone.utc)

        # Coerce numerics
        for float_field in (
            "temperature_c", "temperature_min_c", "temperature_max_c",
            "feels_like_c", "humidity_pct", "wind_speed_kmh", "wind_gust_kmh",
            "pressure_hpa", "visibility_km", "cloud_cover_pct", "rainfall_mm",
            "dew_point_c", "uv_index", "latitude", "longitude",
        ):
            if float_field in mapped:
                mapped[float_field] = _safe_float(mapped[float_field])

        mapped["raw_payload"] = raw  # Store original for audit

        model = CurrentWeather(**mapped)
        return model, None

    except ValidationError as exc:
        error_msg = f"Validation error for district {district_id}: {exc.errors()}"
        logger.warning(error_msg, district_id=district_id)
        return None, error_msg

    except Exception as exc:
        error_msg = f"Unexpected transform error: {exc}"
        logger.error(error_msg, district_id=district_id, exc_info=True)
        return None, error_msg


# ---------------------------------------------------------------------------
# Forecast
# ---------------------------------------------------------------------------

def transform_forecast_list(
    raw_list: List[Dict[str, Any]],
    district_id: str,
) -> Tuple[List[ForecastWeather], List[str]]:
    """Transform a list of forecast day records."""
    models: List[ForecastWeather] = []
    errors: List[str] = []

    for i, raw in enumerate(raw_list):
        try:
            mapped = _remap(raw, {**_CURRENT_FIELD_MAP, **_LOCATION_FIELD_MAP})
            mapped.setdefault("district_id", district_id)

            mapped["observed_at"] = _parse_datetime(
                mapped.pop("issued_at", None) or mapped.pop("forecast_date", None)
            ) or datetime.now(timezone.utc)

            mapped["forecast_for"] = _parse_datetime(
                mapped.pop("date", None) or mapped.pop("forecast_for", None) or mapped.pop("valid_date", None)
            ) or mapped["observed_at"]

            for float_field in (
                "temperature_min_c", "temperature_max_c",
                "humidity_morning_pct", "humidity_evening_pct",
                "wind_speed_kmh", "rainfall_mm", "rainfall_probability_pct",
                "evapotranspiration_mm", "soil_moisture_pct",
                "latitude", "longitude",
            ):
                if float_field in mapped:
                    mapped[float_field] = _safe_float(mapped[float_field])

            mapped["raw_payload"] = raw
            models.append(ForecastWeather(**mapped))
        except (ValidationError, Exception) as exc:
            errors.append(f"Forecast record {i}: {exc}")

    return models, errors


# ---------------------------------------------------------------------------
# Rainfall
# ---------------------------------------------------------------------------

def transform_rainfall(
    raw: Dict[str, Any],
    district_id: str,
    period: str = "daily",
) -> Tuple[Optional[RainfallData], Optional[str]]:
    """Transform rainfall API response."""
    try:
        mapped = _remap(raw, {**_CURRENT_FIELD_MAP, **_LOCATION_FIELD_MAP})
        mapped.setdefault("district_id", district_id)
        mapped["period_type"] = period

        mapped["observed_at"] = _parse_datetime(
            mapped.pop("date", None) or mapped.pop("period_end", None)
        ) or datetime.now(timezone.utc)

        mapped["period_start"] = _parse_datetime(mapped.pop("period_start", None)) or mapped["observed_at"]
        mapped["period_end"] = _parse_datetime(mapped.pop("period_end", None)) or mapped["observed_at"]

        for f in ("rainfall_mm", "normal_rainfall_mm", "departure_pct", "latitude", "longitude"):
            if f in mapped:
                mapped[f] = _safe_float(mapped[f])

        for f in ("rainy_days", "heavy_rain_days", "very_heavy_rain_days", "extremely_heavy_rain_days"):
            if f in mapped:
                mapped[f] = _safe_int(mapped[f])

        mapped["raw_payload"] = raw
        return RainfallData(**mapped), None

    except (ValidationError, Exception) as exc:
        return None, str(exc)


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

def transform_alerts(
    raw_list: List[Dict[str, Any]],
) -> Tuple[List[WeatherAlert], List[str]]:
    """Transform alert list from IMD."""
    models: List[WeatherAlert] = []
    errors: List[str] = []

    LEVEL_MAP = {
        "green": WeatherAlertLevel.GREEN,
        "yellow": WeatherAlertLevel.YELLOW,
        "orange": WeatherAlertLevel.ORANGE,
        "red": WeatherAlertLevel.RED,
        "1": WeatherAlertLevel.GREEN,
        "2": WeatherAlertLevel.YELLOW,
        "3": WeatherAlertLevel.ORANGE,
        "4": WeatherAlertLevel.RED,
    }

    for i, raw in enumerate(raw_list):
        try:
            mapped = {k.lower(): v for k, v in raw.items()}
            mapped.setdefault("district_id", mapped.get("district_id", "NATIONAL"))

            mapped["alert_level"] = LEVEL_MAP.get(
                str(mapped.get("alert_level", "yellow")).lower(),
                WeatherAlertLevel.YELLOW,
            )

            for ts_key in ("valid_from", "valid_until", "issued_at"):
                mapped[ts_key] = _parse_datetime(mapped.get(ts_key)) or datetime.now(timezone.utc)

            mapped["observed_at"] = mapped["issued_at"]
            mapped["raw_payload"] = raw
            models.append(WeatherAlert(**mapped))
        except (ValidationError, Exception) as exc:
            errors.append(f"Alert record {i}: {exc}")

    return models, errors
