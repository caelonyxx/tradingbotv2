"""Exact Binance Spot REST kline response mapping into Stage 3.1 candidates."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation

from momentum_research_lab.data.adapters.base import HistoricalBarsRequest
from momentum_research_lab.data.ingestion.records import (
    CloseTimeConvention,
    ParsedBarCandidate,
    TimestampRole,
    TimestampUnit,
)
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.hashing import sha256_bytes

BINANCE_KLINE_FIELDS = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "base_volume",
    "close_time",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
    "ignore",
)


class KlineMappingError(ValueError):
    """Malformed or unsupported Binance kline row."""


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise KlineMappingError(f"{field} must be an integer timestamp/count")
    try:
        parsed = int(str(value))
    except (TypeError, ValueError) as exc:
        raise KlineMappingError(f"{field} must be an integer") from exc
    if str(value).strip() not in {str(parsed), f"+{parsed}"}:
        raise KlineMappingError(f"{field} must use integer syntax")
    if parsed < 0:
        raise KlineMappingError(f"{field} must be nonnegative")
    return parsed


def _decimal(value: object, field: str) -> Decimal:
    if isinstance(value, (bool, float)):
        raise KlineMappingError(f"{field} must be supplied as an exact decimal string")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise KlineMappingError(f"{field} must be a decimal string") from exc
    if not parsed.is_finite():
        raise KlineMappingError(f"{field} must be finite")
    return parsed


def map_kline_rows(
    rows: Sequence[Sequence[object]],
    *,
    request: HistoricalBarsRequest,
    source_id: SourceId,
    venue_id: VenueId,
    response_body: bytes,
    page_index: int,
    first_source_row: int,
) -> tuple[ParsedBarCandidate, ...]:
    """Map the documented 12-column response without float conversion."""
    digest = sha256_bytes(response_body)
    source_file = f"binance-rest://{request.symbol}/1d/page-{page_index}"
    candidates: list[ParsedBarCandidate] = []
    for index, row in enumerate(rows):
        if len(row) != len(BINANCE_KLINE_FIELDS):
            raise KlineMappingError(
                f"kline row {index} has {len(row)} fields; expected 12"
            )
        values = dict(zip(BINANCE_KLINE_FIELDS, row, strict=True))
        open_us = _integer(values["open_time"], "open_time")
        close_us = _integer(values["close_time"], "close_time")
        bar_start_ns = TimestampNs(open_us * 1_000)
        if not request.start_ns.value <= bar_start_ns.value <= request.end_ns.value:
            continue
        source_fields = tuple(
            (name, str(values[name]))
            for name in BINANCE_KLINE_FIELDS[:-1]
        )
        candidates.append(
            ParsedBarCandidate(
                source_id=source_id,
                venue_id=venue_id,
                instrument_id=request.instrument_id,
                source_file=source_file,
                source_file_hash=digest,
                source_row_number=first_source_row + index,
                source_format="binance_spot_rest_kline_us",
                original_timestamp=str(values["open_time"]),
                original_timestamp_unit=TimestampUnit.UNIX_MICROSECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
                close_time_convention=CloseTimeConvention.INCLUSIVE,
                bar_start_ns=bar_start_ns,
                open=_decimal(values["open"], "open"),
                high=_decimal(values["high"], "high"),
                low=_decimal(values["low"], "low"),
                close=_decimal(values["close"], "close"),
                base_volume=_decimal(values["base_volume"], "base_volume"),
                close_time_ns=TimestampNs(close_us * 1_000),
                quote_volume=_decimal(values["quote_volume"], "quote_volume"),
                trade_count=_integer(values["trade_count"], "trade_count"),
                taker_buy_base_volume=_decimal(
                    values["taker_buy_base_volume"], "taker_buy_base_volume"
                ),
                taker_buy_quote_volume=_decimal(
                    values["taker_buy_quote_volume"], "taker_buy_quote_volume"
                ),
                source_fields=source_fields,
                ignored_fields=(("ignore", str(values["ignore"])),),
            )
        )
    return tuple(candidates)
