"""Canonical instrument metadata snapshot construction and serialization."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from momentum_research_lab.data.adapters.binance.exchange_info import InstrumentMetadataSnapshot
from momentum_research_lab.data.instruments.constraints import map_binance_filters
from momentum_research_lab.domain.enums import InstrumentStatus
from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.instruments import (
    InstrumentConstraints,
    InstrumentIdentity,
    InstrumentMetadataRecord,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class InstrumentSnapshotDocument:
    identity: InstrumentIdentity
    metadata: InstrumentMetadataRecord
    permissions: tuple[str, ...]
    source_documentation_commit: str

    def __post_init__(self) -> None:
        if self.identity.instrument_id != self.metadata.instrument_id:
            raise ValueError("snapshot identity and metadata instrument IDs differ")
        if not self.source_documentation_commit.strip():
            raise ValueError("source documentation commit must be nonempty")

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self)


def _status(value: str) -> InstrumentStatus:
    normalized = value.upper()
    if normalized == "TRADING":
        return InstrumentStatus.ACTIVE
    if normalized in {"BREAK", "HALT"}:
        return InstrumentStatus.HALTED
    if normalized == "DELISTED":
        return InstrumentStatus.DELISTED
    if normalized in {"PENDING_TRADING", "PRE_TRADING"}:
        return InstrumentStatus.INACTIVE
    return InstrumentStatus.UNKNOWN


def _current_eligibility(value: str) -> bool | None:
    normalized = value.upper()
    if normalized == "TRADING":
        return True
    if normalized in {"BREAK", "HALT", "DELISTED", "PENDING_TRADING", "PRE_TRADING"}:
        return False
    return None


def from_exchange_info(
    identity: InstrumentIdentity,
    snapshot: InstrumentMetadataSnapshot,
    *,
    source_id: SourceId,
    raw_response_path: str,
    revision_seq: int,
    supersedes_revision_id: str | None = None,
) -> InstrumentSnapshotDocument:
    """Map a current exchangeInfo response without claiming historical validity."""
    if identity.venue_symbol != snapshot.symbol:
        raise ValueError("explicit canonical identity does not match exchange symbol")
    if identity.base_currency.code != snapshot.base_asset:
        raise ValueError("base currency mapping does not match exchange response")
    if identity.quote_currency.code != snapshot.quote_asset:
        raise ValueError("quote currency mapping does not match exchange response")
    if sha256_bytes(snapshot.raw_response) != snapshot.response_sha256:
        raise ValueError("exchangeInfo raw response hash mismatch")
    mapped = map_binance_filters(snapshot.filters_json)
    retrieved = snapshot.retrieved_at_ns
    revision_digest = sha256_bytes(
        canonical_json_bytes(
            {
                "response_sha256": snapshot.response_sha256,
                "retrieved_at_ns": retrieved.value,
                "source_documentation_commit": snapshot.source_documentation_commit,
                "metadata_schema_version": 1,
            }
        )
    )
    metadata = InstrumentMetadataRecord(
        instrument_id=identity.instrument_id,
        valid_from_ns=retrieved,
        valid_to_ns=None,
        as_of_ingest_ns=retrieved,
        revision_id=f"meta-{revision_digest}",
        status=_status(snapshot.status),
        source_id=source_id,
        constraints=mapped.constraints,
        knowledge_ts_ns=retrieved,
        physical_ingested_at_ns=retrieved,
        revision_seq=revision_seq,
        response_sha256=snapshot.response_sha256,
        metadata_schema_version=1,
        source_filters=mapped.source_filters,
        unknown_source_filters=mapped.unknown_source_filters,
        raw_response_path=raw_response_path,
        historical_evidence=False,
        supersedes_revision_id=supersedes_revision_id,
        listing_at_ns=None,
        delisted_at_ns=None,
        current_eligible=_current_eligibility(snapshot.status),
        source_status=snapshot.status,
        unknown_source_fields=snapshot.unknown_fields_json,
    )
    return InstrumentSnapshotDocument(
        identity=identity,
        metadata=metadata,
        permissions=snapshot.permissions,
        source_documentation_commit=snapshot.source_documentation_commit,
    )


def snapshot_from_bytes(content: bytes) -> InstrumentSnapshotDocument:
    """Decode and validate an immutable instrument metadata snapshot document."""
    data: Any = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("instrument snapshot must be a JSON object")
    identity_data = data["identity"]
    metadata_data = data["metadata"]
    constraints_data = metadata_data["constraints"]
    from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
    from momentum_research_lab.domain.primitives import Currency, Price, Quantity

    def decimal_value(value: object) -> Decimal | None:
        if value is None:
            return None
        if isinstance(value, dict):
            value = value["amount"]
        return Decimal(str(value))

    def price(value: object) -> Price | None:
        parsed = decimal_value(value)
        return Price(parsed) if parsed is not None else None

    def quantity(value: object) -> Quantity | None:
        parsed = decimal_value(value)
        return Quantity(parsed) if parsed is not None else None

    def timestamp(value: object) -> TimestampNs:
        if isinstance(value, dict):
            value = value["value"]
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("instrument snapshot timestamps must be integers")
        return TimestampNs(value)

    constraints = InstrumentConstraints(
        tick_size=price(constraints_data["tick_size"]),
        quantity_step=quantity(constraints_data["quantity_step"]),
        minimum_quantity=quantity(constraints_data["minimum_quantity"]),
        minimum_notional=(
            Decimal(str(constraints_data["minimum_notional"]))
            if constraints_data["minimum_notional"] is not None
            else None
        ),
        minimum_price=price(constraints_data["minimum_price"]),
        maximum_price=price(constraints_data["maximum_price"]),
        maximum_quantity=quantity(constraints_data["maximum_quantity"]),
        maximum_notional=(
            Decimal(str(constraints_data["maximum_notional"]))
            if constraints_data["maximum_notional"] is not None
            else None
        ),
        market_quantity_step=quantity(constraints_data["market_quantity_step"]),
        market_minimum_quantity=quantity(constraints_data["market_minimum_quantity"]),
        market_maximum_quantity=quantity(constraints_data["market_maximum_quantity"]),
    )
    identity = InstrumentIdentity(
        instrument_id=InstrumentId(identity_data["instrument_id"]),
        venue_id=VenueId(identity_data["venue_id"]),
        canonical_symbol=identity_data["canonical_symbol"],
        base_currency=Currency(identity_data["base_currency"]["code"]),
        quote_currency=Currency(identity_data["quote_currency"]["code"]),
        venue_symbol=identity_data["venue_symbol"],
    )
    metadata = InstrumentMetadataRecord(
        instrument_id=InstrumentId(metadata_data["instrument_id"]),
        valid_from_ns=timestamp(metadata_data["valid_from_ns"]),
        valid_to_ns=(
            timestamp(metadata_data["valid_to_ns"])
            if metadata_data["valid_to_ns"] is not None
            else None
        ),
        as_of_ingest_ns=timestamp(metadata_data["as_of_ingest_ns"]),
        revision_id=metadata_data["revision_id"],
        status=InstrumentStatus(metadata_data["status"]),
        source_id=SourceId(metadata_data["source_id"]),
        constraints=constraints,
        knowledge_ts_ns=(
            timestamp(metadata_data["knowledge_ts_ns"])
            if metadata_data["knowledge_ts_ns"] is not None
            else None
        ),
        physical_ingested_at_ns=(
            timestamp(metadata_data["physical_ingested_at_ns"])
            if metadata_data["physical_ingested_at_ns"] is not None
            else None
        ),
        revision_seq=metadata_data["revision_seq"],
        response_sha256=metadata_data["response_sha256"],
        metadata_schema_version=metadata_data["metadata_schema_version"],
        source_filters=tuple(metadata_data["source_filters"]),
        unknown_source_filters=tuple(metadata_data["unknown_source_filters"]),
        raw_response_path=metadata_data["raw_response_path"],
        historical_evidence=metadata_data["historical_evidence"],
        supersedes_revision_id=metadata_data["supersedes_revision_id"],
        retracted=metadata_data["retracted"],
        listing_at_ns=(
            timestamp(metadata_data["listing_at_ns"])
            if metadata_data["listing_at_ns"] is not None
            else None
        ),
        delisted_at_ns=(
            timestamp(metadata_data["delisted_at_ns"])
            if metadata_data["delisted_at_ns"] is not None
            else None
        ),
        current_eligible=metadata_data["current_eligible"],
        source_status=metadata_data["source_status"],
        unknown_source_fields=tuple(metadata_data["unknown_source_fields"]),
        validity_evidence_reference=metadata_data["validity_evidence_reference"],
    )
    return InstrumentSnapshotDocument(
        identity=identity,
        metadata=metadata,
        permissions=tuple(data["permissions"]),
        source_documentation_commit=data["source_documentation_commit"],
    )
