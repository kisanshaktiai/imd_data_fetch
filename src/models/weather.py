"""
src/models/weather.py
Pydantic v2 models for all IMD weather data types.
Provides strict validation, serialization, and type safety across the pipeline.
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------

class WeatherAlertLevel(str, Enum):
    GREEN = "green"
    YELLOW = "yellow"
    ORANGE = "orange"
    RED = "red"


class WindDirection(str, Enum):
    N = "N"; NNE = "NNE"; NE = "NE"; ENE = "ENE"
    E = "E"; ESE = "ESE"; SE = "SE"; SSE = "SSE"
    S = "S"; SSW = "SSW"; SW = "SW"; WSW = "WSW"
    W = "W"; WNW = "WNW"; NW = "NW"; NNW = "NNW"
    CALM = "CALM"; VARIABLE = "VARIABLE"


class PrecipitationType(str, Enum):
    RAIN = "rain"
    DRIZZLE = "drizzle"
    SNOW = "snow"
    HAIL = "hail"
    NONE = "none"


# ---------------------------------------------------------------------------
# Base
# ---------------------------------------------------------------------------

class WeatherBase(BaseModel):
    """Fields common to all weather records."""

    station_id: Optional[str] = None
    district_id: str = Field(..., description="IMD district identifier")
    district_name: Optional[str] = None
    state_code: Optional[str] = None

    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)

    observed_at: datetime = Field(..., description="Observation timestamp (UTC)")
    fetched_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="Pipeline fetch timestamp"
    )
    source_api: str = Field("imd_official", description="API source identifier")
    raw_payload: Optional[Dict[str, Any]] = Field(None, exclude=True)

    @field_validator("observed_at", mode="before")
    @classmethod
    def ensure_utc(cls, v: Any) -> datetime:
        if isinstance(v, str):
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        if isinstance(v, datetime) and v.tzinfo is None:
            import pytz
            v = pytz.timezone("Asia/Kolkata").localize(v).astimezone(timezone.utc)
        return v

    @field_validator("district_id", mode="before")
    @classmethod
    def clean_district_id(cls, v: Any) -> str:
        return str(v).strip().upper()


# ---------------------------------------------------------------------------
# Current Weather
# ---------------------------------------------------------------------------

class CurrentWeather(WeatherBase):
    """Real-time weather observation from IMD station."""

    temperature_c: Optional[float] = Field(None, ge=-50.0, le=60.0, description="°C")
    temperature_min_c: Optional[float] = Field(None, ge=-50.0, le=60.0)
    temperature_max_c: Optional[float] = Field(None, ge=-50.0, le=60.0)
    feels_like_c: Optional[float] = Field(None, ge=-50.0, le=60.0)

    humidity_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    humidity_min_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    humidity_max_pct: Optional[float] = Field(None, ge=0.0, le=100.0)

    wind_speed_kmh: Optional[float] = Field(None, ge=0.0, le=400.0)
    wind_direction: Optional[str] = None
    wind_gust_kmh: Optional[float] = Field(None, ge=0.0, le=400.0)

    pressure_hpa: Optional[float] = Field(None, ge=870.0, le=1085.0)
    visibility_km: Optional[float] = Field(None, ge=0.0, le=200.0)
    cloud_cover_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    uv_index: Optional[float] = Field(None, ge=0.0, le=20.0)
    dew_point_c: Optional[float] = Field(None, ge=-50.0, le=50.0)

    rainfall_mm: Optional[float] = Field(None, ge=0.0, le=2000.0)
    precipitation_type: Optional[PrecipitationType] = None

    weather_condition: Optional[str] = None
    weather_code: Optional[str] = None

    @model_validator(mode="after")
    def validate_temp_range(self) -> "CurrentWeather":
        if (
            self.temperature_min_c is not None
            and self.temperature_max_c is not None
            and self.temperature_min_c > self.temperature_max_c
        ):
            raise ValueError("temperature_min_c cannot exceed temperature_max_c")
        return self


# ---------------------------------------------------------------------------
# Weather Forecast
# ---------------------------------------------------------------------------

class ForecastWeather(WeatherBase):
    """Multi-day forecast record."""

    forecast_for: datetime = Field(..., description="Date/time this forecast is for")
    forecast_issued_at: Optional[datetime] = None
    forecast_horizon_hours: Optional[int] = Field(None, ge=1, le=360)

    temperature_min_c: Optional[float] = Field(None, ge=-50.0, le=60.0)
    temperature_max_c: Optional[float] = Field(None, ge=-50.0, le=60.0)

    humidity_morning_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    humidity_evening_pct: Optional[float] = Field(None, ge=0.0, le=100.0)

    wind_speed_kmh: Optional[float] = Field(None, ge=0.0, le=400.0)
    wind_direction: Optional[str] = None

    rainfall_mm: Optional[float] = Field(None, ge=0.0, le=2000.0)
    rainfall_probability_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    precipitation_type: Optional[PrecipitationType] = None

    weather_condition: Optional[str] = None
    weather_code: Optional[str] = None

    # Agro-specific
    evapotranspiration_mm: Optional[float] = Field(None, ge=0.0, le=50.0)
    soil_moisture_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    frost_risk: Optional[bool] = None
    heat_wave_risk: Optional[bool] = None


# ---------------------------------------------------------------------------
# Hourly Data
# ---------------------------------------------------------------------------

class HourlyWeather(WeatherBase):
    """Hourly granularity weather record."""

    hour: int = Field(..., ge=0, le=23)
    temperature_c: Optional[float] = Field(None, ge=-50.0, le=60.0)
    humidity_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    wind_speed_kmh: Optional[float] = Field(None, ge=0.0, le=400.0)
    wind_direction: Optional[str] = None
    rainfall_mm: Optional[float] = Field(None, ge=0.0, le=500.0)
    pressure_hpa: Optional[float] = Field(None, ge=870.0, le=1085.0)
    cloud_cover_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    weather_code: Optional[str] = None


# ---------------------------------------------------------------------------
# Rainfall
# ---------------------------------------------------------------------------

class RainfallData(WeatherBase):
    """Rainfall accumulation record (daily/weekly/monthly)."""

    period_type: str = Field(..., description="daily | weekly | monthly | cumulative")
    period_start: datetime
    period_end: datetime

    rainfall_mm: float = Field(..., ge=0.0, le=10000.0)
    normal_rainfall_mm: Optional[float] = Field(None, ge=0.0, le=10000.0)
    departure_pct: Optional[float] = None  # % deviation from normal

    rainy_days: Optional[int] = Field(None, ge=0, le=366)
    heavy_rain_days: Optional[int] = Field(None, ge=0, le=366)
    very_heavy_rain_days: Optional[int] = Field(None, ge=0, le=366)
    extremely_heavy_rain_days: Optional[int] = Field(None, ge=0, le=366)

    @model_validator(mode="after")
    def compute_departure(self) -> "RainfallData":
        if (
            self.departure_pct is None
            and self.normal_rainfall_mm
            and self.normal_rainfall_mm > 0
        ):
            self.departure_pct = round(
                ((self.rainfall_mm - self.normal_rainfall_mm) / self.normal_rainfall_mm) * 100,
                2,
            )
        return self


# ---------------------------------------------------------------------------
# Weather Alert
# ---------------------------------------------------------------------------

class WeatherAlert(WeatherBase):
    """IMD extreme weather warning/alert."""

    alert_id: str = Field(..., description="Unique alert identifier from IMD")
    alert_level: WeatherAlertLevel
    alert_type: str = Field(..., description="e.g. cyclone, flood, drought, heat_wave")
    headline: str
    description: Optional[str] = None

    valid_from: datetime
    valid_until: datetime
    issued_at: datetime

    affected_districts: List[str] = Field(default_factory=list)
    affected_states: List[str] = Field(default_factory=list)

    wind_speed_kmh: Optional[float] = None
    storm_surge_m: Optional[float] = None
    expected_rainfall_mm: Optional[float] = None

    is_active: bool = True
    source_bulletin_url: Optional[str] = None


# ---------------------------------------------------------------------------
# Sync Log
# ---------------------------------------------------------------------------

class SyncLog(BaseModel):
    """Record of each pipeline execution."""

    run_id: str
    github_run_number: Optional[str] = None
    started_at: datetime
    finished_at: Optional[datetime] = None
    status: str = "running"  # running | success | partial | failed

    districts_processed: int = 0
    records_fetched: int = 0
    records_inserted: int = 0
    records_updated: int = 0
    records_skipped: int = 0
    records_failed: int = 0

    api_calls_made: int = 0
    api_calls_failed: int = 0
    duration_seconds: Optional[float] = None

    error_summary: Optional[str] = None
    warnings: List[str] = Field(default_factory=list)
