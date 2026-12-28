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


class SchedulerError(EventEngineError):
    default_code = "MRL-SCHEDULER"
    default_subsystem = "scheduler"


class QueueCapacityExceededError(SchedulerError):
    default_code = "MRL-SCHEDULER-QUEUE-CAPACITY"


class OrderingConflictError(SchedulerError):
    default_code = "MRL-SCHEDULER-ORDERING-CONFLICT"


class InvalidSchedulerEventError(SchedulerError):
    default_code = "MRL-SCHEDULER-EVENT-INVALID"


class LateEventError(SchedulerError):
    default_code = "MRL-SCHEDULER-LATE-EVENT"


class ClockRegressionError(SchedulerError):
    default_code = "MRL-SCHEDULER-CLOCK-REGRESSION"


class BarrierNotReadyError(SchedulerError):
    default_code = "MRL-SCHEDULER-BARRIER-NOT-READY"


class BarrierStateError(SchedulerError):
    default_code = "MRL-SCHEDULER-BARRIER-STATE"


class WatermarkError(SchedulerError):
    default_code = "MRL-SCHEDULER-WATERMARK"


class TimerError(SchedulerError):
    default_code = "MRL-SCHEDULER-TIMER"


class EventCascadeLimitError(SchedulerError):
    default_code = "MRL-SCHEDULER-CASCADE-LIMIT"


class SchedulerProcessingError(SchedulerError):
    default_code = "MRL-SCHEDULER-PROCESSING"


class ReplayEngineError(EventEngineError):
    default_code = "MRL-REPLAY"
    default_subsystem = "replay"


class JournalError(ReplayEngineError):
    default_code = "MRL-REPLAY-JOURNAL"


class JournalIntegrityError(JournalError):
    default_code = "MRL-REPLAY-JOURNAL-INTEGRITY"


class CheckpointError(ReplayEngineError):
    default_code = "MRL-REPLAY-CHECKPOINT"


class CheckpointCompatibilityError(CheckpointError):
    default_code = "MRL-REPLAY-CHECKPOINT-COMPATIBILITY"


class RecoveryError(ReplayEngineError):
    default_code = "MRL-REPLAY-RECOVERY"
