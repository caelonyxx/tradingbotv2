"""Explicit Arrow schema and lossless DailyBar conversion helpers."""

from __future__ import annotations

import json
from decimal import Decimal, localcontext
from typing import Any

import pyarrow as pa  # type: ignore[import-untyped]

from momentum_research_lab.domain.enums import AvailabilityBasis, MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs

STORAGE_SCHEMA_VERSION = 1
DECIMAL_PRECISION = 76
DECIMAL_SCALE = 38
_DECIMAL_TYPE = pa.decimal256(DECIMAL_PRECISION, DECIMAL_SCALE)

ARROW_SCHEMA = pa.schema(
    [
        pa.field("instrument_id", pa.string(), nullable=False),
        pa.field("venue_id", pa.string(), nullable=False),
        pa.field("interval", pa.string(), nullable=False),
        pa.field("bar_start_ns", pa.int64(), nullable=False),
        pa.field("bar_end_ns", pa.int64(), nullable=False),
        pa.field("as_of_ingest_ns", pa.int64(), nullable=False),
        pa.field("physical_ingested_at_ns", pa.int64(), nullable=False),
        pa.field("source_published_at_ns", pa.int64(), nullable=True),
        pa.field("open", _DECIMAL_TYPE, nullable=False),
        pa.field("high", _DECIMAL_TYPE, nullable=False),
        pa.field("low", _DECIMAL_TYPE, nullable=False),
        pa.field("close", _DECIMAL_TYPE, nullable=False),
        pa.field("base_volume", _DECIMAL_TYPE, nullable=False),
        pa.field("quote_volume", _DECIMAL_TYPE, nullable=True),
        pa.field("trade_count", pa.int64(), nullable=True),
        pa.field("taker_buy_base_volume", _DECIMAL_TYPE, nullable=True),
        pa.field("taker_buy_quote_volume", _DECIMAL_TYPE, nullable=True),
        pa.field("availability_basis", pa.string(), nullable=False),
        pa.field("availability_model_id", pa.string(), nullable=True),
        pa.field("availability_model_parameters_json", pa.string(), nullable=True),
        pa.field("source_id", pa.string(), nullable=False),
        pa.field("source_file", pa.string(), nullable=True),
        pa.field("source_file_hash", pa.string(), nullable=False),
        pa.field("source_row", pa.int64(), nullable=True),
        pa.field("revision_id", pa.string(), nullable=False),
        pa.field("parser_version", pa.string(), nullable=True),
        pa.field("validator_version", pa.string(), nullable=True),
    ],
    metadata={
        b"mrl.storage_schema_version": str(STORAGE_SCHEMA_VERSION).encode(),
        b"mrl.timestamp_encoding": b"unix_epoch_nanoseconds_utc",
        b"mrl.decimal_encoding": b"decimal256(76,38)_exact_no_rounding",
    },
)


class DecimalPrecisionError(ValueError):
    """A Decimal cannot be represented by the versioned Arrow decimal type exactly."""


def validate_decimal_precision(value: Decimal, *, field_name: str) -> None:
    if not value.is_finite():
        raise DecimalPrecisionError(f"{field_name} must be finite")
    with localcontext() as context:
        context.prec = 100
        scaled = value.scaleb(DECIMAL_SCALE)
        if scaled != scaled.to_integral_value():
            raise DecimalPrecisionError(
                f"{field_name} exceeds the exact {DECIMAL_SCALE}-digit fractional scale"
            )
        integer_digits = len(str(abs(int(scaled)))) if scaled else 1
        if integer_digits > DECIMAL_PRECISION:
            raise DecimalPrecisionError(
                f"{field_name} exceeds decimal256({DECIMAL_PRECISION},{DECIMAL_SCALE})"
            )


def daily_bar_to_row(bar: DailyBar) -> dict[str, Any]:
    if bar.physical_ingested_at_ns is None:
        raise ValueError("Parquet storage requires physical_ingested_at_ns")
    if bar.source_file_hash is None:
        raise ValueError("Parquet storage requires source_file_hash")
    decimal_values = {
        "open": bar.open.amount,
        "high": bar.high.amount,
        "low": bar.low.amount,
        "close": bar.close.amount,
        "base_volume": bar.base_volume.amount,
        "quote_volume": bar.quote_volume,
        "taker_buy_base_volume": bar.taker_buy_base_volume,
        "taker_buy_quote_volume": bar.taker_buy_quote_volume,
    }
    for field_name, value in decimal_values.items():
        if value is not None:
            validate_decimal_precision(value, field_name=field_name)
    parameters_json = (
        json.dumps(dict(bar.availability_model_parameters), sort_keys=True, separators=(",", ":"))
        if bar.availability_model_parameters
        else None
    )
    return {
        "instrument_id": str(bar.instrument_id),
        "venue_id": str(bar.venue_id),
        "interval": bar.interval.value,
        "bar_start_ns": bar.bar_start_ns.value,
        "bar_end_ns": bar.bar_end_ns.value,
        "as_of_ingest_ns": bar.as_of_ingest_ns.value,
        "physical_ingested_at_ns": bar.physical_ingested_at_ns.value,
        "source_published_at_ns": (
            bar.source_published_at_ns.value if bar.source_published_at_ns is not None else None
        ),
        "open": bar.open.amount,
        "high": bar.high.amount,
        "low": bar.low.amount,
        "close": bar.close.amount,
        "base_volume": bar.base_volume.amount,
        "quote_volume": bar.quote_volume,
        "trade_count": bar.trade_count,
        "taker_buy_base_volume": bar.taker_buy_base_volume,
        "taker_buy_quote_volume": bar.taker_buy_quote_volume,
        "availability_basis": bar.availability_basis.value,
        "availability_model_id": bar.availability_model_id,
        "availability_model_parameters_json": parameters_json,
        "source_id": str(bar.source_id),
        "source_file": bar.source_file,
        "source_file_hash": bar.source_file_hash,
        "source_row": bar.source_row,
        "revision_id": bar.revision_id,
        "parser_version": bar.parser_version,
        "validator_version": bar.validator_version,
    }


def bars_to_table(bars: tuple[DailyBar, ...] | list[DailyBar]) -> pa.Table:
    rows = [daily_bar_to_row(bar) for bar in bars]
    return pa.Table.from_pylist(rows, schema=ARROW_SCHEMA)


def validate_arrow_schema(schema: pa.Schema) -> None:
    if not schema.remove_metadata().equals(ARROW_SCHEMA.remove_metadata()):
        raise ValueError("Parquet fields do not match the versioned MRL storage schema")
    metadata = schema.metadata or {}
    if metadata.get(b"mrl.storage_schema_version") != str(STORAGE_SCHEMA_VERSION).encode():
        raise ValueError("Parquet storage schema version is missing or unsupported")
    if metadata.get(b"mrl.decimal_encoding") != b"decimal256(76,38)_exact_no_rounding":
        raise ValueError("Parquet decimal encoding metadata is missing or unsupported")


def table_to_bars(table: pa.Table) -> tuple[DailyBar, ...]:
    validate_arrow_schema(table.schema)
    result: list[DailyBar] = []
    for row in table.to_pylist():
        parameters_payload = row["availability_model_parameters_json"]
        if parameters_payload is None:
            parameters: tuple[tuple[str, str], ...] = ()
        else:
            decoded = json.loads(parameters_payload)
            if not isinstance(decoded, dict):
                raise ValueError("availability model parameters must be a JSON object")
            parameters = tuple(sorted((str(key), str(value)) for key, value in decoded.items()))
        source_published = row["source_published_at_ns"]
        result.append(
            DailyBar(
                instrument_id=InstrumentId(row["instrument_id"]),
                venue_id=VenueId(row["venue_id"]),
                interval=MarketDataInterval(row["interval"]),
                bar_start_ns=TimestampNs(row["bar_start_ns"]),
                bar_end_ns=TimestampNs(row["bar_end_ns"]),
                available_at_ns=TimestampNs(row["as_of_ingest_ns"]),
                open=Price(row["open"]),
                high=Price(row["high"]),
                low=Price(row["low"]),
                close=Price(row["close"]),
                base_volume=Quantity(row["base_volume"]),
                source_id=SourceId(row["source_id"]),
                revision_id=row["revision_id"],
                quote_volume=row["quote_volume"],
                trade_count=row["trade_count"],
                source_row=row["source_row"],
                physical_ingested_at_ns=TimestampNs(row["physical_ingested_at_ns"]),
                source_published_at_ns=(
                    TimestampNs(source_published) if source_published is not None else None
                ),
                availability_basis=AvailabilityBasis(row["availability_basis"]),
                availability_model_id=row["availability_model_id"],
                availability_model_parameters=parameters,
                source_file_hash=row["source_file_hash"],
                source_file=row["source_file"],
                taker_buy_base_volume=row["taker_buy_base_volume"],
                taker_buy_quote_volume=row["taker_buy_quote_volume"],
                parser_version=row["parser_version"],
                validator_version=row["validator_version"],
            )
        )
    return tuple(result)
