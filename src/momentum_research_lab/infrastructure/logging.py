"""Idempotent structured logging with scoped, redacted execution context."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, TextIO

from momentum_research_lab.infrastructure.errors import LoggingConfigurationError

_LOG_CONTEXT: ContextVar[Mapping[str, Any] | None] = ContextVar("mrl_log_context", default=None)


class LoggingSettings(Protocol):
    """Structural contract satisfied by validated logging configuration."""

    level: str
    format: str
    output: str
    include_timestamp: bool
    include_run_id: bool
    redact_sensitive_fields: bool


_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|credential|api[_-]?key|authorization|private[_-]?key)",
    re.I,
)
_SENSITIVE_TEXT = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization)\s*([=:])\s*([^\s,;]+)"
)


def _redact(value: Any, *, enabled: bool) -> Any:
    if not enabled:
        return value
    if isinstance(value, Mapping):
        redacted_items: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _SENSITIVE_KEY.search(key_text):
                redacted_items[key_text] = "[REDACTED]"
            else:
                redacted_items[key_text] = _redact(item, enabled=True)
        return redacted_items
    if isinstance(value, (list, tuple)):
        return [_redact(item, enabled=True) for item in value]
    if isinstance(value, str):
        return _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)


@contextmanager
def log_context(**values: Any) -> Iterator[None]:
    """Temporarily bind identifiers and structured fields to the current context."""
    merged = dict(_LOG_CONTEXT.get() or {})
    merged.update(values)
    token = _LOG_CONTEXT.set(merged)
    try:
        yield
    finally:
        _LOG_CONTEXT.reset(token)


class ContextualLoggerAdapter(logging.LoggerAdapter[logging.Logger]):
    """Logger adapter that adds explicit fields without mutating global state."""

    def process(
        self, msg: Any, kwargs: MutableMapping[str, Any]
    ) -> tuple[Any, MutableMapping[str, Any]]:
        extra = dict(kwargs.get("extra") or {})
        context = dict(extra.get("mrl_context") or {})
        if self.extra is not None:
            context.update(self.extra)
        extra["mrl_context"] = context
        kwargs["extra"] = extra
        return msg, kwargs


class JsonFormatter(logging.Formatter):
    """Emit one deterministic JSON object per log record."""

    def __init__(
        self,
        *,
        include_timestamp: bool = True,
        include_run_id: bool = True,
        redact_sensitive_fields: bool = True,
    ) -> None:
        super().__init__()
        self.include_timestamp = include_timestamp
        self.include_run_id = include_run_id
        self.redact_sensitive_fields = redact_sensitive_fields

    def format(self, record: logging.LogRecord) -> str:
        context = dict(_LOG_CONTEXT.get() or {})
        context.update(getattr(record, "mrl_context", {}) or {})
        for key in ("run_id", "experiment_id", "event_id", "error_code"):
            if hasattr(record, key):
                context[key] = getattr(record, key)
        record_context = record.__dict__.get("context")
        if isinstance(record_context, Mapping):
            context.update(record_context)
        payload: dict[str, Any] = {
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if self.include_timestamp:
            payload["timestamp"] = (
                datetime.fromtimestamp(record.created, UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )
        if not self.include_run_id:
            context.pop("run_id", None)
        if context:
            payload["context"] = _redact(context, enabled=self.redact_sensitive_fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        if self.redact_sensitive_fields:
            payload["message"] = _redact(payload["message"], enabled=True)
            if "exception" in payload:
                payload["exception"] = _redact(payload["exception"], enabled=True)
        return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class HumanReadableFormatter(logging.Formatter):
    """Readable UTC development formatter."""

    def __init__(self, *, include_timestamp: bool = True, include_run_id: bool = True) -> None:
        super().__init__()
        self.include_timestamp = include_timestamp
        self.include_run_id = include_run_id

    def format(self, record: logging.LogRecord) -> str:
        context = dict(_LOG_CONTEXT.get() or {})
        context.update(getattr(record, "mrl_context", {}) or {})
        run_id = context.get("run_id", getattr(record, "run_id", None))
        pieces: list[str] = []
        if self.include_timestamp:
            pieces.append(
                datetime.fromtimestamp(record.created, UTC)
                .isoformat(timespec="milliseconds")
                .replace("+00:00", "Z")
            )
        pieces.extend((record.levelname, record.name))
        if self.include_run_id and run_id is not None:
            pieces.append(f"run_id={run_id}")
        message = _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", record.getMessage())
        pieces.append(message)
        if record.exc_info:
            pieces.append(self.formatException(record.exc_info))
        return " ".join(pieces)


def get_logger(name: str, *, context: Mapping[str, Any] | None = None) -> ContextualLoggerAdapter:
    """Return a logger adapter with immutable-at-call-time contextual fields."""
    return ContextualLoggerAdapter(logging.getLogger(name), dict(context or {}))


def configure_logging(
    settings: LoggingSettings,
    *,
    logger_name: str = "momentum_research_lab",
    stream: TextIO | None = None,
) -> logging.Logger:
    """Configure one owned handler; repeated calls never add duplicate handlers."""
    logger = logging.getLogger(logger_name)
    logger.setLevel(getattr(logging, settings.level))
    logger.propagate = False
    owned = [
        handler for handler in logger.handlers if getattr(handler, "_mrl_owned_handler", False)
    ]
    if settings.output == "stderr":
        target: logging.Handler = logging.StreamHandler(stream or sys.stderr)
    elif settings.output == "stdout":
        target = logging.StreamHandler(stream or sys.stdout)
    else:
        try:
            target = logging.FileHandler(Path(settings.output), encoding="utf-8")
        except OSError as exc:
            raise LoggingConfigurationError(
                "unable to open configured log destination",
                context={"output": settings.output, "error": str(exc)},
            ) from exc
    target.__dict__["_mrl_owned_handler"] = True
    target.setLevel(getattr(logging, settings.level))
    if settings.format == "json":
        target.setFormatter(
            JsonFormatter(
                include_timestamp=settings.include_timestamp,
                include_run_id=settings.include_run_id,
                redact_sensitive_fields=settings.redact_sensitive_fields,
            )
        )
    else:
        target.setFormatter(
            HumanReadableFormatter(
                include_timestamp=settings.include_timestamp,
                include_run_id=settings.include_run_id,
            )
        )
    for handler in owned:
        logger.removeHandler(handler)
        handler.close()
    logger.addHandler(target)
    return logger
