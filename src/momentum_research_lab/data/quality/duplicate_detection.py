"""Deterministic duplicate identity and conflict classification."""

from __future__ import annotations

from decimal import Decimal

from momentum_research_lab.data.ingestion.records import ParsedBarCandidate


def duplicate_key(candidate: ParsedBarCandidate) -> tuple[str, str, str, int]:
    return (
        str(candidate.venue_id),
        str(candidate.instrument_id),
        candidate.interval.value,
        candidate.bar_start_ns.value,
    )


def same_observation(left: ParsedBarCandidate, right: ParsedBarCandidate) -> bool:
    """Compare market semantics, not source provenance or source row position."""
    fields = (
        "open",
        "high",
        "low",
        "close",
        "base_volume",
        "quote_volume",
        "trade_count",
        "taker_buy_base_volume",
        "taker_buy_quote_volume",
        "close_time_ns",
        "close_time_convention",
        "timestamp_role",
        "interval",
    )
    return all(getattr(left, field) == getattr(right, field) for field in fields)


def decimal_fingerprint(candidate: ParsedBarCandidate) -> tuple[Decimal | int | None, ...]:
    return (
        candidate.open,
        candidate.high,
        candidate.low,
        candidate.close,
        candidate.base_volume,
        candidate.quote_volume,
        candidate.trade_count,
        candidate.taker_buy_base_volume,
        candidate.taker_buy_quote_volume,
    )
