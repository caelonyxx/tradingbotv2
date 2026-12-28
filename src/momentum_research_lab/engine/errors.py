"""Structured failures raised by the deterministic event engine."""

from momentum_research_lab.infrastructure.errors import ResearchLabError


class EventEngineError(ResearchLabError):
    default_code = "MRL-EVENT"
    default_subsystem = "event-engine"


class UnsupportedEventError(EventEngineError):
    default_code = "MRL-EVENT-UNSUPPORTED"


class EventSchemaError(EventEngineError):
    default_code = "MRL-EVENT-SCHEMA"


class HandlerRegistrationError(EventEngineError):
    default_code = "MRL-EVENT-HANDLER-REGISTRATION"


class UnhandledEventError(EventEngineError):
    default_code = "MRL-EVENT-UNHANDLED"


class HandlerExecutionError(EventEngineError):
    default_code = "MRL-EVENT-HANDLER-EXECUTION"


class InvalidDerivedEventError(EventEngineError):
    default_code = "MRL-EVENT-DERIVED-INVALID"


class IdempotencyConflictError(EventEngineError):
    default_code = "MRL-EVENT-IDEMPOTENCY"
