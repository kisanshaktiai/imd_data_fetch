"""
src/utils/logger.py
Enterprise-grade structured JSON logging for the IMD weather ingestion pipeline.
Masks sensitive values and writes to both stdout and rotating file handlers.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

import structlog
from pythonjsonlogger import jsonlogger


# ---------------------------------------------------------------------------
# Sensitive field masking
# ---------------------------------------------------------------------------

_SENSITIVE_PATTERNS = re.compile(
    r"(api[_-]?key|token|password|secret|service[_-]?key|auth|bearer)",
    re.IGNORECASE,
)


def _mask_sensitive(event_dict: Dict[str, Any]) -> Dict[str, Any]:
    """Structlog processor: masks sensitive fields in log events."""
    for key in list(event_dict.keys()):
        if _SENSITIVE_PATTERNS.search(str(key)):
            event_dict[key] = "***MASKED***"
    # Also scan string values for bearer tokens
    if "message" in event_dict:
        event_dict["message"] = re.sub(
            r"Bearer\s+\S+", "Bearer ***MASKED***", str(event_dict["message"])
        )
    return event_dict


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

def setup_logging(
    level: str = "INFO",
    log_dir: Optional[str] = "logs",
    run_id: Optional[str] = None,
) -> structlog.BoundLogger:
    """
    Configure structlog + standard library logging.

    Returns a pre-bound logger with run_id context.
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)

    # ---- stdlib root logger ----
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    root_logger.handlers.clear()

    formatter = jsonlogger.JsonFormatter(
        fmt="%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    # Stdout handler
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setFormatter(formatter)
    stdout_handler.setLevel(numeric_level)
    root_logger.addHandler(stdout_handler)

    # File handler (rotating, 10 MB × 5 files)
    if log_dir:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        log_file = os.path.join(log_dir, "weather_sync.log")
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=10 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(numeric_level)
        root_logger.addHandler(file_handler)

        # Separate error log
        error_log_file = os.path.join(log_dir, "errors.log")
        error_handler = logging.handlers.RotatingFileHandler(
            error_log_file,
            maxBytes=5 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        error_handler.setFormatter(formatter)
        error_handler.setLevel(logging.ERROR)
        root_logger.addHandler(error_handler)

    # ---- structlog configuration ----
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            _mask_sensitive,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.ExceptionRenderer(),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    logger = structlog.get_logger("imd_ingestion")

    if run_id:
        structlog.contextvars.bind_contextvars(run_id=run_id)

    logger.info(
        "Logging initialized",
        level=level,
        log_dir=log_dir,
        run_id=run_id,
    )

    return logger


def get_logger(name: str = "imd_ingestion") -> structlog.BoundLogger:
    """Get a named structlog logger."""
    return structlog.get_logger(name)


# ---------------------------------------------------------------------------
# Timing context manager
# ---------------------------------------------------------------------------

class TimedOperation:
    """Context manager that logs operation duration."""

    def __init__(self, operation: str, logger: Optional[Any] = None, **extra: Any):
        self.operation = operation
        self.logger = logger or get_logger()
        self.extra = extra
        self._start: float = 0.0

    def __enter__(self) -> "TimedOperation":
        self._start = time.perf_counter()
        self.logger.debug(f"{self.operation} started", **self.extra)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        elapsed = round(time.perf_counter() - self._start, 3)
        if exc_type:
            self.logger.error(
                f"{self.operation} failed",
                duration_s=elapsed,
                error=str(exc_val),
                **self.extra,
            )
        else:
            self.logger.info(
                f"{self.operation} completed",
                duration_s=elapsed,
                **self.extra,
            )
        return False  # Don't suppress exceptions
