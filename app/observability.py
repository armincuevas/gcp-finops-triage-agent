from __future__ import annotations

import json
import logging
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

# Configure OpenTelemetry Tracer
_provider = TracerProvider(resource=Resource.create({"service.name": "gcp-finops-triage-agent"}))
_provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
trace.set_tracer_provider(_provider)
tracer = trace.get_tracer("finops.triage")

# Regex patterns for sensitive-data redaction (Billing Account IDs, emails, API keys)
_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b[0-9A-Za-z]{6}-[0-9A-Za-z]{6}-[0-9A-Za-z]{6}\b"), "[REDACTED_BILLING_ID]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"), "[REDACTED_API_KEY]"),
]


def redact_sensitive(value: Any) -> Any:
    """Recursively scrubs PII, emails, and GCP billing account IDs from log payloads."""
    if isinstance(value, str):
        redacted = value
        for pattern, replacement in _REDACTION_PATTERNS:
            redacted = pattern.sub(replacement, redacted)
        return redacted
    if isinstance(value, dict):
        return {k: redact_sensitive(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_sensitive(item) for item in value]
    return value


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_sensitive(record.getMessage()),
        }
        if hasattr(record, "extra_fields"):
            payload.update(redact_sensitive(record.extra_fields))
        return json.dumps(payload, default=str)


def get_logger(name: str = "finops") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(_JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


log = get_logger()


def log_intent(agent_name: str, incident_id: str, action: str, details: dict[str, Any]) -> None:
    """Logs explicit agent INTENT before mutating state or calling external APIs."""
    log.info(
        f"INTENT: {agent_name} plans to execute '{action}'",
        extra={
            "extra_fields": {
                "event_type": "AGENT_INTENT",
                "agent": agent_name,
                "incident_id": incident_id,
                "action": action,
                "details": details,
            }
        },
    )


def log_outcome(
    agent_name: str, incident_id: str, action: str, status: str, result: dict[str, Any]
) -> None:
    """Logs explicit agent OUTCOME after a tool or policy decision completes."""
    log.info(
        f"OUTCOME: {agent_name} completed '{action}' with status='{status}'",
        extra={
            "extra_fields": {
                "event_type": "AGENT_OUTCOME",
                "agent": agent_name,
                "incident_id": incident_id,
                "action": action,
                "status": status,
                "result": result,
            }
        },
    )


@contextmanager
def traced_operation(span_name: str, attributes: dict[str, Any] | None = None) -> Iterator[Any]:
    """OpenTelemetry span helper with automatic sensitive-attribute redaction."""
    with tracer.start_as_current_span(span_name) as span:
        if attributes:
            for k, v in redact_sensitive(attributes).items():
                span.set_attribute(k, str(v))
        yield span
