"""Expected UTC daily-bar coverage and missing-interval detection."""

from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.data.ingestion.records import ParsedBarCandidate
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs

_NS_PER_DAY = 86_400_000_000_000


@dataclass(frozen=True, slots=True)
class MissingInterval:
    venue_id: VenueId
    instrument_id: InstrumentId
    interval: MarketDataInterval
    bar_start_ns: TimestampNs

    def __post_init__(self) -> None:
        if self.interval is not MarketDataInterval.ONE_DAY:
            raise ValueError("Stage 3.2 currently supports daily gap detection only")
        if self.bar_start_ns.value % _NS_PER_DAY != 0:
            raise ValueError("missing daily interval must be UTC aligned")


def detect_missing_intervals(
    candidates: tuple[ParsedBarCandidate, ...],
    *,
    expected_start_ns: TimestampNs | None = None,
    expected_end_ns: TimestampNs | None = None,
) -> tuple[MissingInterval, ...]:
    """Find absent daily bar starts; never synthesize or forward-fill observations."""
    groups: dict[
        tuple[VenueId, InstrumentId, MarketDataInterval], set[int]
    ] = {}
    for candidate in candidates:
        key = (candidate.venue_id, candidate.instrument_id, candidate.interval)
        groups.setdefault(key, set()).add(candidate.bar_start_ns.value)

    missing: list[MissingInterval] = []
    for (venue_id, instrument_id, interval), starts in sorted(
        groups.items(), key=lambda item: tuple(str(part) for part in item[0])
    ):
        if interval is not MarketDataInterval.ONE_DAY:
            continue
        start = expected_start_ns.value if expected_start_ns is not None else min(starts)
        end = expected_end_ns.value if expected_end_ns is not None else max(starts)
        if start % _NS_PER_DAY or end % _NS_PER_DAY:
            raise ValueError("expected daily coverage boundaries must align to UTC midnight")
        if end < start:
            raise ValueError("expected coverage end must not precede start")
        present = starts
        current = start
        while current <= end:
            if current not in present:
                missing.append(
                    MissingInterval(
                        venue_id,
                        instrument_id,
                        interval,
                        TimestampNs(current),
                    )
                )
            current += _NS_PER_DAY
    return tuple(missing)
