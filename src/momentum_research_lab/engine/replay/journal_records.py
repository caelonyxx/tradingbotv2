"""Typed append-only journal records and explicit event-envelope reconstruction."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from momentum_research_lab.domain.enums import EventType
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.events.payloads import (
    DataQualityPayload,
    EntityReferencePayload,
    MarketDataReferencePayload,
    OrderBatchReadyPayload,
    OrderLifecyclePayload,
    SimulatedFillPayload,
    SystemPayload,
    TimerPayload,
)
from momentum_research_lab.engine.events.registry import EventRegistry
from momentum_research_lab.engine.scheduler.ordering import EventOrderingKey
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes, to_primitive


class JournalStatus(StrEnum):
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    ACCEPTED = "ACCEPTED"
    DISPATCHED = "DISPATCHED"
    COMMITTED = "COMMITTED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


def event_to_primitive(event: EventEnvelope) -> dict[str, Any]:
    """Serialize an event using the canonical domain serializer."""
    value = to_primitive(event)
    if not isinstance(value, dict):
        raise TypeError("event serializer did not produce an object")
    return value


def event_from_primitive(
    value: dict[str, Any], registry: EventRegistry, *, validate: bool = True
) -> EventEnvelope:
    """Reconstruct only explicitly registered payload types; never import arbitrary classes."""
    try:
        event_type = EventType(value["event_type"])
        definition = registry.definition(event_type)
        raw = value["payload"]
        if not isinstance(raw, dict):
            raise TypeError("event payload must be an object")
        payload_type = definition.payload_type
        payload: Any
        if payload_type is MarketDataReferencePayload:
            payload = MarketDataReferencePayload(
                dataset_id=DatasetId(raw["dataset_id"]),
                dataset_revision_id=DatasetRevisionId(raw["dataset_revision_id"]),
                instrument_id=InstrumentId(raw["instrument_id"]),
                source_id=SourceId(raw["source_id"]),
                source_record_id=raw["source_record_id"],
                source_revision_id=raw["source_revision_id"],
                event_kind=raw["event_kind"],
                valid_from_ns=TimestampNs(raw["valid_from_ns"]),
                valid_to_ns=(
                    None if raw["valid_to_ns"] is None else TimestampNs(raw["valid_to_ns"])
                ),
            )
        elif payload_type is TimerPayload:
            payload = TimerPayload(
                raw["timer_id"], TimestampNs(raw["scheduled_at_ns"]), raw["recurrence_index"]
            )
        elif payload_type is DataQualityPayload:
            payload = DataQualityPayload(
                raw["anomaly_code"], raw["severity"], raw["description"], raw["source_record_id"]
            )
        elif payload_type is EntityReferencePayload:
            payload = EntityReferencePayload(
                raw["entity_id"],
                raw["revision_id"],
                None if raw["effective_at_ns"] is None else TimestampNs(raw["effective_at_ns"]),
            )
        elif payload_type is OrderLifecyclePayload:
            payload = OrderLifecyclePayload(
                order_id=raw["order_id"],
                idempotency_key=raw["idempotency_key"],
                client_order_id=raw["client_order_id"],
                accepted_quantity=raw["accepted_quantity"],
                requested_leaves_quantity=raw["requested_leaves_quantity"],
                replacement_sequence=raw["replacement_sequence"],
                rejection_code=raw["rejection_code"],
                reason=raw["reason"],
            )
        elif payload_type is OrderBatchReadyPayload:
            payload = OrderBatchReadyPayload(
                raw["batch_id"], raw["idempotency_key"], raw["execution_timestamp_ns"]
            )
        elif payload_type is SimulatedFillPayload:
            payload = SimulatedFillPayload(
                order_id=raw["order_id"],
                fill_id=raw["fill_id"],
                idempotency_key=raw["idempotency_key"],
                instrument_id=raw["instrument_id"],
                side=raw["side"],
                fill_quantity=raw["fill_quantity"],
                fill_price=raw["fill_price"],
                reference_price=raw["reference_price"],
                commission=raw["commission"],
                commission_currency=raw["commission_currency"],
                execution_timestamp_ns=raw["execution_timestamp_ns"],
                market_data_event_id=raw["market_data_event_id"],
                execution_model_id=raw["execution_model_id"],
                execution_model_version=raw["execution_model_version"],
                dataset_revision_id=raw["dataset_revision_id"],
                liquidity_flag=raw["liquidity_flag"],
            )
        elif payload_type is SystemPayload:
            payload = SystemPayload(
                raw["action"],
                None if raw["run_id"] is None else RunId(raw["run_id"]),
                None if raw["correlation_id"] is None else EventId(raw["correlation_id"]),
                raw["detail"],
            )
        else:
            raise TypeError(f"unsupported registered payload type: {payload_type.__name__}")

        def timestamp(name: str) -> TimestampNs | None:
            raw_timestamp = value[name]
            return None if raw_timestamp is None else TimestampNs(raw_timestamp)

        event = EventEnvelope(
            event_id=EventId(value["event_id"]),
            event_type=event_type,
            source_id=SourceId(value["source_id"]),
            ingest_ts_ns=TimestampNs(value["ingest_ts_ns"]),
            schema_version=value["schema_version"],
            payload=payload,
            source_sequence=value["source_sequence"],
            exchange_ts_ns=timestamp("exchange_ts_ns"),
            recv_ts_ns=timestamp("recv_ts_ns"),
            source_priority=value["source_priority"],
            source_record_ordinal=value["source_record_ordinal"],
            ingest_sequence=value["ingest_sequence"],
            derived_event_ordinal=value["derived_event_ordinal"],
            available_at_ns=timestamp("available_at_ns"),
            barrier_ts_ns=timestamp("barrier_ts_ns"),
            idempotency_key=value["idempotency_key"],
            correlation_id=(
                None if value["correlation_id"] is None else EventId(value["correlation_id"])
            ),
            causation_id=(
                None if value["causation_id"] is None else EventId(value["causation_id"])
            ),
            producer_category=value["producer_category"],
        )
        if validate:
            registry.validate(event)
        return event
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid or unsupported journal event envelope") from exc


@dataclass(frozen=True, slots=True)
class JournalRecord:
    schema_version: int
    journal_sequence: int
    status: JournalStatus
    event: EventEnvelope
    ordering_key: EventOrderingKey | None
    processing_sequence: int | None
    source_provenance: tuple[tuple[str, str], ...]
    transition_metadata: tuple[tuple[str, str], ...]
    content_digest: str
    previous_record_hash: str | None
    record_hash: str
    replay_id: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported journal record schema version")
        if (
            isinstance(self.journal_sequence, bool)
            or not isinstance(self.journal_sequence, int)
            or self.journal_sequence < 1
        ):
            raise ValueError("journal sequence must be a positive integer")
        if self.processing_sequence is not None and (
            isinstance(self.processing_sequence, bool)
            or not isinstance(self.processing_sequence, int)
            or self.processing_sequence < 0
        ):
            raise ValueError("processing sequence must be nonnegative")
        for digest in (self.content_digest, self.record_hash):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("journal digests must be lowercase SHA-256")
        if self.previous_record_hash is not None and (
            len(self.previous_record_hash) != 64
            or any(char not in "0123456789abcdef" for char in self.previous_record_hash)
        ):
            raise ValueError("previous record hash must be lowercase SHA-256")
        if any(not key.strip() for key, _ in self.source_provenance + self.transition_metadata):
            raise ValueError("journal metadata keys must be nonempty")

    def hash_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "journal_sequence": self.journal_sequence,
            "status": self.status.value,
            "event": event_to_primitive(self.event),
            "ordering_key": None if self.ordering_key is None else self.ordering_key.as_tuple(),
            "processing_sequence": self.processing_sequence,
            "source_provenance": self.source_provenance,
            "transition_metadata": self.transition_metadata,
            "content_digest": self.content_digest,
            "previous_record_hash": self.previous_record_hash,
            "replay_id": self.replay_id,
        }

    def to_bytes(self) -> bytes:
        return canonical_json_bytes({**self.hash_payload(), "record_hash": self.record_hash})

    @classmethod
    def from_dict(cls, value: dict[str, Any], registry: EventRegistry) -> JournalRecord:
        raw_key = value["ordering_key"]
        key = None
        if raw_key is not None:
            if len(raw_key) != 9:
                raise ValueError("journal ordering key has an invalid shape")
            key = EventOrderingKey(*raw_key)
        status = JournalStatus(value["status"])
        return cls(
            schema_version=value["schema_version"],
            journal_sequence=value["journal_sequence"],
            status=status,
            event=event_from_primitive(
                value["event"],
                registry,
                validate=status not in {JournalStatus.RECEIVED, JournalStatus.REJECTED},
            ),
            ordering_key=key,
            processing_sequence=value["processing_sequence"],
            source_provenance=tuple((str(k), str(v)) for k, v in value["source_provenance"]),
            transition_metadata=tuple((str(k), str(v)) for k, v in value["transition_metadata"]),
            content_digest=value["content_digest"],
            previous_record_hash=value["previous_record_hash"],
            record_hash=value["record_hash"],
            replay_id=value["replay_id"],
        )
