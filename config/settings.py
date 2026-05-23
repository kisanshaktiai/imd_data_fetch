"""
config/settings.py
Centralized, environment-driven configuration for the IMD weather ingestion system.
All secrets are loaded from environment variables / GitHub Secrets — never hardcoded.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class IMDAPISettings(BaseSettings):
    """IMD API authentication and endpoint configuration."""

    model_config = SettingsConfigDict(env_prefix="IMD_API_", extra="ignore")

    base_url: str = Field(..., description="IMD API base URL")
    key: str = Field(..., description="IMD API key / token")
    user_id: Optional[str] = Field(None, description="IMD API user ID (if required)")

    # Endpoint paths (relative to base_url)
    endpoint_current: str = Field("/current", description="Current weather endpoint")
    endpoint_forecast: str = Field("/forecast", description="Forecast endpoint")
    endpoint_rainfall: str = Field("/rainfall", description="Rainfall data endpoint")
    endpoint_alerts: str = Field("/alerts", description="Extreme weather alerts endpoint")
    endpoint_district: str = Field("/district", description="District-level data endpoint")

    # HTTP tuning
    timeout_seconds: int = Field(30, description="Request timeout in seconds")
    max_retries: int = Field(5, description="Max retry attempts")
    retry_wait_min: float = Field(1.0, description="Min retry wait seconds")
    retry_wait_max: float = Field(60.0, description="Max retry wait seconds")
    rate_limit_per_minute: int = Field(60, description="API rate limit (requests/min)")


class SupabaseSettings(BaseSettings):
    """Supabase connection settings."""

    model_config = SettingsConfigDict(env_prefix="SUPABASE_", extra="ignore")

    url: str = Field(..., description="Supabase project URL")
    service_key: str = Field(..., description="Supabase service role key (never anon key)")

    # Direct PostgreSQL connection (for schema inspection and bulk ops)
    db_host: Optional[str] = Field(None, description="Direct DB host (optional)")
    db_port: int = Field(5432, description="Database port")
    db_name: str = Field("postgres", description="Database name")
    db_user: str = Field("postgres", description="Database user")
    db_password: Optional[str] = Field(None, description="Database password")

    # Pool settings
    pool_size: int = Field(5, description="Connection pool size")
    pool_timeout: int = Field(30, description="Pool timeout seconds")

    @field_validator("url")
    @classmethod
    def validate_url(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("Supabase URL must use HTTPS")
        return v.rstrip("/")


class PipelineSettings(BaseSettings):
    """Pipeline behavior and feature flags."""

    model_config = SettingsConfigDict(extra="ignore")

    log_level: str = Field("INFO", description="Logging level")
    dry_run: bool = Field(False, description="If True, skip all DB writes")
    force_full_sync: bool = Field(False, description="Force full historical re-sync")
    districts_filter: str = Field("", description="Comma-separated district IDs to process")

    batch_size: int = Field(500, description="DB batch insert size")
    max_workers: int = Field(4, description="Max concurrent API workers")

    # GitHub Actions context
    github_run_id: Optional[str] = Field(None, env="GITHUB_RUN_ID")
    github_run_number: Optional[str] = Field(None, env="GITHUB_RUN_NUMBER")

    # Log file path
    log_dir: str = Field("logs", description="Directory for log files")

    @property
    def district_ids(self) -> List[str]:
        """Parse district filter into a list."""
        if not self.districts_filter:
            return []
        return [d.strip() for d in self.districts_filter.split(",") if d.strip()]


class Settings(BaseSettings):
    """Root settings — composes all sub-settings."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    imd: IMDAPISettings = Field(default_factory=IMDAPISettings)
    supabase: SupabaseSettings = Field(default_factory=SupabaseSettings)
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()
