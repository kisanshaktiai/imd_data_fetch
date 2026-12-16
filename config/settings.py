"""
Centralized configuration for the IMD weather ingestion system.

IMD API product paths are configured explicitly. The official catalogue currently
documents versioned paths under /api/v1 (for example current_wx and cityforecast).
Authentication header names are configurable because IMD access instructions may
differ by account/API product; do not assume a generic X-API-Key contract.
"""
from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class IMDAPISettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="IMD_API_", extra="ignore")

    base_url: str = Field(
        "https://api.imd.gov.in/api/v1",
        description="IMD API v1 base URL (override only as instructed by IMD)",
    )
    key: str = Field(..., description="IMD API credential")
    user_id: Optional[str] = Field(None, description="Optional IMD account/user identifier")

    # Official product paths from https://api.imd.gov.in/public/api_reference.html
    endpoint_current: str = Field("/current_wx")
    endpoint_forecast: str = Field("/cityforecast")
    endpoint_forecast_location: str = Field("/cityforecastloc")
    endpoint_forecast_mapping: str = Field("/cityforecast_mapping")
    endpoint_district_nowcast: str = Field("/districtnowcast")
    endpoint_station_nowcast: str = Field("/stationnowcast")
    endpoint_aws: str = Field("/aws_data")
    endpoint_aws_mapping: str = Field("/aws_data_mapping")
    endpoint_district_warning: str = Field("/districtwarning")
    endpoint_district_rainfall: str = Field("/districtrainfall")

    # Auth contract is configurable, not hard-coded to an unverified header.
    auth_header_name: str = Field("X-API-Key")
    auth_header_prefix: str = Field("")
    user_id_header_name: Optional[str] = Field("X-User-ID")

    timeout_seconds: int = Field(30, ge=1, le=180)
    max_retries: int = Field(3, ge=0, le=10)
    retry_wait_min: float = Field(1.0, ge=0)
    retry_wait_max: float = Field(20.0, ge=1)
    rate_limit_per_minute: int = Field(30, ge=1, le=600)


class SupabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SUPABASE_", extra="ignore")
    url: str = Field(...)
    service_key: str = Field(...)

    db_host: Optional[str] = None
    db_port: int = 5432
    db_name: str = "postgres"
    db_user: str = "postgres"
    db_password: Optional[str] = None
    pool_size: int = 5
    pool_timeout: int = 30

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if not value.startswith("https://"):
            raise ValueError("Supabase URL must use HTTPS")
        return value.rstrip("/")


class PipelineSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")
    log_level: str = "INFO"
    dry_run: bool = False
    force_full_sync: bool = False
    districts_filter: str = ""
    max_workers: int = 2
    batch_size: int = 200
    log_dir: str = "logs"

    github_run_id: Optional[str] = Field(None, validation_alias="GITHUB_RUN_ID")
    github_run_number: Optional[str] = Field(None, validation_alias="GITHUB_RUN_NUMBER")

    @property
    def district_ids(self) -> List[str]:
        return [part.strip() for part in self.districts_filter.split(",") if part.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")
    imd: IMDAPISettings = Field(default_factory=IMDAPISettings)
    supabase: SupabaseSettings = Field(default_factory=SupabaseSettings)
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
