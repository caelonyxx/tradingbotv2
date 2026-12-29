"""Typed, versioned payload contracts for canonical event categories."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    OrderId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent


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
class SystemPayload:
    action: str
    run_id: RunId | None = None
    correlation_id: EventId | None = None
    detail: str | None = None

    def __post_init__(self) -> None:
        if not self.action.strip():
            raise ValueError("system action must be nonempty")


@dataclass(frozen=True, slots=True)
class OmsEventPayload:
    """Typed Stage 4 event payload; execution-specific records remain opaque here."""

    action: str
    timestamp_ns: TimestampNs
    order_intent: OrderIntent | None = None
    order_id: OrderId | None = None
    reason: str | None = None
    simulated_fill: object | None = None
    instrument_identity: InstrumentIdentity | None = None
    replace_request: object | None = None
    rejection_code: str | None = None

    def __post_init__(self) -> None:
        if not self.action.strip():
            raise ValueError("OMS event action must be nonempty")
        if self.action == "NEW" and self.order_intent is None:
            raise ValueError("NEW OMS event requires an order intent")
        if self.action == "FILL":
            if self.simulated_fill is None or self.instrument_identity is None:
                raise ValueError("FILL OMS event requires fill and instrument identity")
        if self.action not in ("NEW", "FILL") and self.order_id is None:
            raise ValueError("OMS lifecycle event requires order ID")
        if self.action in ("REJECT", "CANCEL_REJECT", "REPLACE_REJECT"):
            if self.reason is None or not self.reason.strip():
                raise ValueError("rejection event requires a reason")
        if self.action == "REPLACE_REQUEST" and self.replace_request is None:
            raise ValueError("replace request event requires replacement details")
        if self.action in ("EXPIRE", "MARK_ORPHANED", "REQUIRE_RECONCILIATION"):
            if self.reason is None or not self.reason.strip():
                raise ValueError("recovery event requires a reason")
