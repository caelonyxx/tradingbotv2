"""Typed, versioned payload contracts for canonical event categories."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class MarketDataReferencePayload:
    """Reference an immutable Stage 3 market-data record without copying its row."""

    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    instrument_id: InstrumentId
    source_id: SourceId
    source_record_id: str
    source_revision_id: str
    event_kind: str
    valid_from_ns: TimestampNs
    valid_to_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        if not self.source_record_id.strip() or not self.source_revision_id.strip():
            raise ValueError("market-data source record and revision IDs must be nonempty")
        if not self.event_kind.strip():
            raise ValueError("market-data event kind must be nonempty")
        if self.valid_to_ns is not None and self.valid_to_ns.value <= self.valid_from_ns.value:
            raise ValueError("market-data valid-to must follow valid-from")


@dataclass(frozen=True, slots=True)
class TimerPayload:
    timer_id: str
    scheduled_at_ns: TimestampNs
    recurrence_index: int = 0

    def __post_init__(self) -> None:
        if not self.timer_id.strip():
            raise ValueError("timer_id must be nonempty")
        if (
            isinstance(self.recurrence_index, bool)
            or not isinstance(self.recurrence_index, int)
            or self.recurrence_index < 0
        ):
            raise ValueError("recurrence_index must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class DataQualityPayload:
    anomaly_code: str
    severity: str
    description: str
    source_record_id: str | None = None

    def __post_init__(self) -> None:
        if not self.anomaly_code.strip() or not self.severity.strip():
            raise ValueError("quality anomaly code and severity must be nonempty")
        if not self.description.strip():
            raise ValueError("quality description must be nonempty")


@dataclass(frozen=True, slots=True)
class EntityReferencePayload:
    """Typed reference payload reserved for downstream domain event categories."""

    entity_id: str
    revision_id: str | None = None
    effective_at_ns: TimestampNs | None = None

    def __post_init__(self) -> None:
        if not self.entity_id.strip():
            raise ValueError("entity_id must be nonempty")
        if self.revision_id is not None and not self.revision_id.strip():
            raise ValueError("revision_id must be nonempty when supplied")


@dataclass(frozen=True, slots=True)
class SimulatedFillPayload:
    """Replay-safe primitive payload for one deterministic simulated fill."""

    order_id: str
    fill_id: str
    idempotency_key: str
    instrument_id: str
    side: str
    fill_quantity: str
    fill_price: str
    reference_price: str
    commission: str
    commission_currency: str
    execution_timestamp_ns: int
    market_data_event_id: str
    execution_model_id: str
    execution_model_version: str
    dataset_revision_id: str
    liquidity_flag: str

    def __post_init__(self) -> None:
        for name in (
            "order_id",
            "fill_id",
            "idempotency_key",
            "instrument_id",
            "side",
            "commission_currency",
            "market_data_event_id",
            "execution_model_id",
            "execution_model_version",
            "dataset_revision_id",
            "liquidity_flag",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        for name in ("fill_quantity", "fill_price", "reference_price", "commission"):
            try:
                value = Decimal(getattr(self, name))
            except (InvalidOperation, TypeError) as exc:
                raise ValueError(f"{name} must be a valid Decimal string") from exc
            if not value.is_finite():
                raise ValueError(f"{name} must be finite")
            if name != "commission" and value <= 0:
                raise ValueError(f"{name} must be positive")
            if name == "commission" and value < 0:
                raise ValueError("commission must be nonnegative")
        if (
            isinstance(self.execution_timestamp_ns, bool)
            or not isinstance(self.execution_timestamp_ns, int)
            or self.execution_timestamp_ns < 0
        ):
            raise ValueError("execution timestamp must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class SystemPayload:
    action: str
    run_id: RunId | None = None
    correlation_id: EventId | None = None
    detail: str | None = None

    def __post_init__(self) -> None:
        if not self.action.strip():
            raise ValueError("system action must be nonempty")


@dataclass(frozen=True, slots=True)
class OrderLifecyclePayload:
    """Idempotent OMS command/acknowledgment payload carried by Stage 4 events."""

    order_id: str
    idempotency_key: str
    client_order_id: str | None = None
    accepted_quantity: str | None = None
    requested_leaves_quantity: str | None = None
    replacement_sequence: int | None = None
    rejection_code: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if not self.order_id.strip() or not self.idempotency_key.strip():
            raise ValueError("OMS lifecycle order and idempotency identities must be nonempty")
        for name in ("client_order_id", "rejection_code", "reason"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"{name} must be nonempty when supplied")
        for name in ("accepted_quantity", "requested_leaves_quantity"):
            value = getattr(self, name)
            if value is not None:
                try:
                    parsed = Decimal(value)
                except (InvalidOperation, TypeError) as exc:
                    raise ValueError(f"{name} must be a valid Decimal string") from exc
                if not parsed.is_finite() or parsed <= 0:
                    raise ValueError(f"{name} must be finite and positive")
        if self.replacement_sequence is not None and (
            isinstance(self.replacement_sequence, bool)
            or not isinstance(self.replacement_sequence, int)
            or self.replacement_sequence < 1
        ):
            raise ValueError("replacement sequence must be a positive integer")


@dataclass(frozen=True, slots=True)
class OrderBatchReadyPayload:
    """References an immutable, already-registered buy batch awaiting post-sell sizing."""

    batch_id: str
    idempotency_key: str
    execution_timestamp_ns: int

    def __post_init__(self) -> None:
        if not self.batch_id.strip() or not self.idempotency_key.strip():
            raise ValueError("buy batch identity and idempotency key must be nonempty")
        if (
            isinstance(self.execution_timestamp_ns, bool)
            or not isinstance(self.execution_timestamp_ns, int)
            or self.execution_timestamp_ns < 0
        ):
            raise ValueError("buy batch execution timestamp must be nonnegative")
