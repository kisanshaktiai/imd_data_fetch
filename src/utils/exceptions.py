"""
src/utils/exceptions.py
Custom exception hierarchy for clear, structured error handling across the pipeline.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


class IMDIngestionError(Exception):
    """Base exception for all pipeline errors."""

    def __init__(self, message: str, context: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.context = context or {}

    def __str__(self) -> str:
        if self.context:
            return f"{super().__str__()} | context={self.context}"
        return super().__str__()


# ---------------------------------------------------------------------------
# API Errors
# ---------------------------------------------------------------------------

class IMDAPIError(IMDIngestionError):
    """IMD API communication error."""

    def __init__(self, message: str, status_code: Optional[int] = None, **kwargs: Any):
        super().__init__(message, context={"status_code": status_code, **kwargs})
        self.status_code = status_code


class IMDAuthError(IMDAPIError):
    """Authentication / authorization failure."""
    pass


class IMDRateLimitError(IMDAPIError):
    """Rate limit exceeded."""

    def __init__(self, message: str, retry_after: Optional[int] = None, **kwargs: Any):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class IMDAPITimeoutError(IMDAPIError):
    """API request timed out."""
    pass


class IMDInvalidResponseError(IMDAPIError):
    """API returned malformed or unexpected response."""
    pass


class IMDEndpointNotAvailableError(IMDAPIError):
    """Specific IMD endpoint is temporarily unavailable."""
    pass


# ---------------------------------------------------------------------------
# Validation Errors
# ---------------------------------------------------------------------------

class WeatherValidationError(IMDIngestionError):
    """Weather record failed Pydantic validation."""

    def __init__(self, message: str, record: Optional[Dict[str, Any]] = None, **kwargs: Any):
        super().__init__(message, context={"record_snippet": str(record)[:200] if record else None})
        self.record = record


class AnomalousWeatherValueError(WeatherValidationError):
    """Weather value is technically valid but statistically anomalous."""
    pass


# ---------------------------------------------------------------------------
# Database Errors
# ---------------------------------------------------------------------------

class DatabaseError(IMDIngestionError):
    """Supabase / PostgreSQL error."""
    pass


class SchemaInspectionError(DatabaseError):
    """Failed to inspect or verify database schema."""
    pass


class SchemaMismatchError(DatabaseError):
    """Detected schema mismatch between expected and actual table structure."""

    def __init__(self, table: str, mismatches: list, **kwargs: Any):
        super().__init__(
            f"Schema mismatch in table '{table}': {mismatches}",
            context={"table": table, "mismatches": mismatches},
        )
        self.table = table
        self.mismatches = mismatches


class UpsertError(DatabaseError):
    """Failed to upsert record(s) to database."""
    pass


class BatchInsertError(DatabaseError):
    """Batch insert operation failed."""

    def __init__(self, message: str, failed_count: int = 0, **kwargs: Any):
        super().__init__(message, context={"failed_count": failed_count})
        self.failed_count = failed_count


# ---------------------------------------------------------------------------
# Pipeline Errors
# ---------------------------------------------------------------------------

class PipelineConfigError(IMDIngestionError):
    """Missing or invalid pipeline configuration."""
    pass


class PartialPipelineError(IMDIngestionError):
    """Pipeline completed with some failures (not a full crash)."""

    def __init__(self, message: str, failed_districts: list, **kwargs: Any):
        super().__init__(message, context={"failed_districts": failed_districts})
        self.failed_districts = failed_districts
