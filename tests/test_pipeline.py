"""
tests/test_pipeline.py
Unit tests for the IMD weather ingestion pipeline.
Uses mocked HTTP responses — no real API calls.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest
import responses as resp_mock

from src.api.response_transformer import (
    transform_current_weather,
    transform_forecast_list,
    transform_rainfall,
)
from src.models.weather import CurrentWeather, ForecastWeather, RainfallData


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

SAMPLE_CURRENT = {
    "dist_code": "MH001",
    "dist_name": "Mumbai",
    "state": "MH",
    "obs_time": "2025-06-15T08:30:00+05:30",
    "temp": 32.4,
    "min_temp": 28.1,
    "max_temp": 36.5,
    "rh": 78.0,
    "wind_speed": 15.2,
    "wind_dir": "SW",
    "pressure": 1008.5,
    "rf": 12.3,
    "weather": "Partly Cloudy",
    "lat": 19.0760,
    "lon": 72.8777,
}

SAMPLE_FORECAST = [
    {
        "dist_code": "MH001",
        "date": "2025-06-16",
        "issued_at": "2025-06-15T06:00:00+05:30",
        "min_temp": 27.0,
        "max_temp": 35.0,
        "rh": 80.0,
        "wind_speed": 12.0,
        "wind_dir": "W",
        "rainfall": 5.0,
        "rain_prob": 65.0,
        "weather": "Thunderstorm likely",
    },
    {
        "dist_code": "MH001",
        "date": "2025-06-17",
        "issued_at": "2025-06-15T06:00:00+05:30",
        "min_temp": 26.5,
        "max_temp": 33.0,
        "rh": 85.0,
        "wind_speed": 18.0,
        "wind_dir": "SW",
        "rainfall": 25.0,
        "rain_prob": 90.0,
        "weather": "Heavy rain",
    },
]

SAMPLE_RAINFALL = {
    "dist_code": "MH001",
    "period_start": "2025-06-15T00:00:00+05:30",
    "period_end": "2025-06-15T23:59:59+05:30",
    "rainfall_mm": 47.3,
    "normal_rainfall_mm": 20.0,
    "rainy_days": 1,
}


# ---------------------------------------------------------------------------
# Current weather tests
# ---------------------------------------------------------------------------

class TestTransformCurrentWeather:

    def test_valid_current_weather(self) -> None:
        model, err = transform_current_weather(SAMPLE_CURRENT, "MH001")
        assert err is None
        assert model is not None
        assert isinstance(model, CurrentWeather)
        assert model.district_id == "MH001"
        assert model.temperature_c == pytest.approx(32.4)
        assert model.humidity_pct == pytest.approx(78.0)
        assert model.rainfall_mm == pytest.approx(12.3)

    def test_temperature_out_of_range_rejected(self) -> None:
        bad = {**SAMPLE_CURRENT, "temp": 999}
        model, err = transform_current_weather(bad, "MH001")
        assert model is None
        assert err is not None

    def test_missing_temperature_is_ok(self) -> None:
        partial = {k: v for k, v in SAMPLE_CURRENT.items() if k != "temp"}
        model, err = transform_current_weather(partial, "MH001")
        assert model is not None
        assert model.temperature_c is None

    def test_null_string_values_become_none(self) -> None:
        with_null = {**SAMPLE_CURRENT, "temp": "NA", "wind_speed": "-"}
        model, err = transform_current_weather(with_null, "MH001")
        assert model is not None
        assert model.temperature_c is None
        assert model.wind_speed_kmh is None

    def test_district_id_uppercased(self) -> None:
        model, _ = transform_current_weather(SAMPLE_CURRENT, "mh001")
        assert model.district_id == "MH001"

    def test_missing_timestamp_defaults_to_now(self) -> None:
        no_ts = {k: v for k, v in SAMPLE_CURRENT.items()
                 if k not in ("obs_time", "observed_at", "date_time")}
        model, err = transform_current_weather(no_ts, "MH001")
        assert model is not None
        assert model.observed_at is not None


# ---------------------------------------------------------------------------
# Forecast tests
# ---------------------------------------------------------------------------

class TestTransformForecast:

    def test_valid_forecast_list(self) -> None:
        models, errors = transform_forecast_list(SAMPLE_FORECAST, "MH001")
        assert len(errors) == 0
        assert len(models) == 2
        assert all(isinstance(m, ForecastWeather) for m in models)

    def test_partial_failures_do_not_crash(self) -> None:
        # A record that is technically parseable (has district_id) but no weather fields
        # ForecastWeather has all-optional weather fields, so it parses as an empty record
        bad_record = {"completely": "wrong", "dist_code": "MH001"}
        mixed = SAMPLE_FORECAST + [bad_record]
        models, errors = transform_forecast_list(mixed, "MH001")
        # All 3 parse (empty records are accepted); no hard errors
        assert len(models) == 3
        assert len(errors) == 0
        # The bad record has no temperature
        assert models[2].temperature_min_c is None

    def test_empty_list_returns_empty(self) -> None:
        models, errors = transform_forecast_list([], "MH001")
        assert models == []
        assert errors == []

    def test_forecast_temp_range(self) -> None:
        models, _ = transform_forecast_list(SAMPLE_FORECAST, "MH001")
        assert models[0].temperature_min_c == pytest.approx(27.0)
        assert models[0].temperature_max_c == pytest.approx(35.0)


# ---------------------------------------------------------------------------
# Rainfall tests
# ---------------------------------------------------------------------------

class TestTransformRainfall:

    def test_valid_rainfall(self) -> None:
        model, err = transform_rainfall(SAMPLE_RAINFALL, "MH001", "daily")
        assert err is None
        assert isinstance(model, RainfallData)
        assert model.rainfall_mm == pytest.approx(47.3)

    def test_departure_pct_auto_computed(self) -> None:
        model, _ = transform_rainfall(SAMPLE_RAINFALL, "MH001", "daily")
        assert model.departure_pct is not None
        # (47.3 - 20.0) / 20.0 * 100 = 136.5
        assert model.departure_pct == pytest.approx(136.5, rel=0.01)

    def test_negative_rainfall_rejected(self) -> None:
        bad = {**SAMPLE_RAINFALL, "rainfall_mm": -5.0}
        model, err = transform_rainfall(bad, "MH001", "daily")
        assert model is None
        assert err is not None


# ---------------------------------------------------------------------------
# Model validation tests
# ---------------------------------------------------------------------------

class TestWeatherModelValidation:

    def test_min_exceeds_max_raises(self) -> None:
        with pytest.raises(Exception):
            CurrentWeather(
                district_id="MH001",
                observed_at=datetime.now(timezone.utc),
                temperature_min_c=40.0,
                temperature_max_c=30.0,
            )

    def test_humidity_range_enforced(self) -> None:
        with pytest.raises(Exception):
            CurrentWeather(
                district_id="MH001",
                observed_at=datetime.now(timezone.utc),
                humidity_pct=150.0,
            )

    def test_coordinate_range_enforced(self) -> None:
        with pytest.raises(Exception):
            CurrentWeather(
                district_id="MH001",
                observed_at=datetime.now(timezone.utc),
                latitude=200.0,
            )
