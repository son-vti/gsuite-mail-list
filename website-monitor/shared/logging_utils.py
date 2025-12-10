"""Logging utilities for structured logging on GCP."""

import json
import logging
import os
import sys
import traceback
from datetime import datetime
from typing import Optional
import uuid


# Global trace ID for the current request/run
_trace_id: Optional[str] = None


def get_trace_id() -> str:
    """Get current trace ID or generate new one."""
    global _trace_id
    if _trace_id is None:
        # Check for Cloud Run trace header
        _trace_id = os.environ.get("X_CLOUD_TRACE_CONTEXT", "")
        if _trace_id:
            _trace_id = _trace_id.split("/")[0]
        else:
            _trace_id = str(uuid.uuid4())[:8]
    return _trace_id


def set_trace_id(trace_id: str):
    """Set trace ID for the current request/run."""
    global _trace_id
    _trace_id = trace_id


class StructuredFormatter(logging.Formatter):
    """JSON formatter for Cloud Logging."""

    SEVERITY_MAP = {
        logging.DEBUG: "DEBUG",
        logging.INFO: "INFO",
        logging.WARNING: "WARNING",
        logging.ERROR: "ERROR",
        logging.CRITICAL: "CRITICAL",
    }

    def __init__(self, service_name: str = "website-monitor"):
        super().__init__()
        self.service_name = service_name
        self.project_id = os.environ.get("GCP_PROJECT", "")

    def format(self, record: logging.LogRecord) -> str:
        """Format log record as JSON."""
        # Base log entry
        log_entry = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "severity": self.SEVERITY_MAP.get(record.levelno, "DEFAULT"),
            "message": record.getMessage(),
            "service": self.service_name,
        }

        # Add trace ID if available
        trace_id = get_trace_id()
        if trace_id and self.project_id:
            log_entry["logging.googleapis.com/trace"] = (
                f"projects/{self.project_id}/traces/{trace_id}"
            )
        elif trace_id:
            log_entry["trace_id"] = trace_id

        # Add source location
        log_entry["logging.googleapis.com/sourceLocation"] = {
            "file": record.pathname,
            "line": record.lineno,
            "function": record.funcName,
        }

        # Add exception info if present
        if record.exc_info:
            log_entry["exception"] = {
                "type": record.exc_info[0].__name__ if record.exc_info[0] else "",
                "message": str(record.exc_info[1]) if record.exc_info[1] else "",
                "stacktrace": "".join(traceback.format_exception(*record.exc_info)),
            }

        # Add custom fields from extra
        if hasattr(record, "extra_fields"):
            log_entry.update(record.extra_fields)

        # Add common context fields
        for field in ["url", "url_hash", "batch_id", "snapshot_id", "finding_id", "run_id"]:
            if hasattr(record, field):
                log_entry[field] = getattr(record, field)

        return json.dumps(log_entry, ensure_ascii=False, default=str)


class ContextAdapter(logging.LoggerAdapter):
    """Logger adapter that adds context to all log messages."""

    def process(self, msg, kwargs):
        """Add context to log message."""
        extra = kwargs.get("extra", {})

        # Merge context from adapter
        if self.extra:
            extra.update(self.extra)

        # Store extra fields for structured formatter
        kwargs["extra"] = {"extra_fields": extra}

        return msg, kwargs


def setup_logging(
    service_name: str = "website-monitor",
    level: str = "INFO",
    structured: bool = True,
) -> logging.Logger:
    """Set up logging with optional structured output.

    Args:
        service_name: Name of the service for logs
        level: Log level
        structured: If True, output JSON for Cloud Logging

    Returns:
        Configured logger
    """
    # Get or create logger
    logger = logging.getLogger(service_name)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # Remove existing handlers
    logger.handlers.clear()

    # Create handler
    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(logger.level)

    # Set formatter
    if structured:
        handler.setFormatter(StructuredFormatter(service_name))
    else:
        handler.setFormatter(logging.Formatter(
            "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
        ))

    logger.addHandler(handler)

    # Prevent propagation to root logger
    logger.propagate = False

    return logger


def get_logger(
    service_name: str = "website-monitor",
    context: dict = None,
) -> ContextAdapter:
    """Get logger with optional context.

    Args:
        service_name: Name of the service
        context: Context to add to all log messages

    Returns:
        Logger adapter with context
    """
    logger = logging.getLogger(service_name)
    return ContextAdapter(logger, context or {})


class LogContext:
    """Context manager for adding temporary log context."""

    def __init__(self, logger: ContextAdapter, **kwargs):
        self.logger = logger
        self.kwargs = kwargs
        self.old_extra = None

    def __enter__(self):
        self.old_extra = self.logger.extra.copy() if self.logger.extra else {}
        if self.logger.extra:
            self.logger.extra.update(self.kwargs)
        else:
            self.logger.extra = self.kwargs
        return self.logger

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.logger.extra = self.old_extra


# Metrics helper
class MetricsCollector:
    """Simple metrics collector for Cloud Monitoring."""

    def __init__(self, service_name: str = "website-monitor"):
        self.service_name = service_name
        self.metrics = {}
        self.logger = get_logger(f"{service_name}-metrics")

    def increment(self, name: str, value: int = 1, labels: dict = None):
        """Increment a counter metric."""
        key = self._make_key(name, labels)
        self.metrics[key] = self.metrics.get(key, 0) + value

    def gauge(self, name: str, value: float, labels: dict = None):
        """Set a gauge metric."""
        key = self._make_key(name, labels)
        self.metrics[key] = value

    def _make_key(self, name: str, labels: dict = None) -> str:
        """Create unique key for metric."""
        if labels:
            label_str = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
            return f"{name}:{label_str}"
        return name

    def flush(self):
        """Log all metrics (for Cloud Logging export to Monitoring)."""
        for key, value in self.metrics.items():
            name = key.split(":")[0]
            self.logger.info(
                f"metric:{name}",
                extra={
                    "metric_name": name,
                    "metric_value": value,
                    "metric_key": key,
                }
            )
        self.metrics.clear()
