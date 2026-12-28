import io
import json
from uuid import uuid4

from momentum_research_lab.config.models import LoggingConfig
from momentum_research_lab.infrastructure.logging import (
    configure_logging,
    get_logger,
    log_context,
)


def test_json_logging_propagates_context_and_redacts_secrets() -> None:
    stream = io.StringIO()
    name = f"mrl.test.{uuid4().hex}"
    logger = configure_logging(
        LoggingConfig(format="json", output="stderr", redact_sensitive_fields=True),
        logger_name=name,
        stream=stream,
    )
    adapter = get_logger(name, context={"experiment_id": "exp-1"})
    with log_context(run_id="run-1", api_key="secret-value"):
        adapter.info("request password=hunter2", extra={"event_id": "event-1"})
    record = json.loads(stream.getvalue())
    assert record["context"]["run_id"] == "run-1"
    assert record["context"]["experiment_id"] == "exp-1"
    assert record["context"]["api_key"] == "[REDACTED]"
    assert record["context"]["event_id"] == "event-1"
    assert "hunter2" not in record["message"]
    logger.handlers.clear()


def test_logging_configuration_is_idempotent() -> None:
    stream = io.StringIO()
    name = f"mrl.test.{uuid4().hex}"
    settings = LoggingConfig(format="text", output="stderr")
    logger = configure_logging(settings, logger_name=name, stream=stream)
    configure_logging(settings, logger_name=name, stream=stream)
    assert len([h for h in logger.handlers if getattr(h, "_mrl_owned_handler", False)]) == 1
    logger.info("message")
    assert "message" in stream.getvalue()
    logger.handlers.clear()


def test_logger_preserves_exception_tracebacks() -> None:
    stream = io.StringIO()
    name = f"mrl.test.{uuid4().hex}"
    logger = configure_logging(
        LoggingConfig(format="json", output="stderr"),
        logger_name=name,
        stream=stream,
    )
    try:
        raise RuntimeError("expected failure")
    except RuntimeError:
        logger.exception("operation failed")
    record = json.loads(stream.getvalue())
    assert "RuntimeError: expected failure" in record["exception"]
    logger.handlers.clear()
