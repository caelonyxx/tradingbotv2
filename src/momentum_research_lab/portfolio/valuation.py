"""Point-in-time position marking with strict and indicative modes."""

from dataclasses import dataclass, replace
from enum import StrEnum

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Price, TimestampNs
from momentum_research_lab.portfolio.errors import ValuationError
from momentum_research_lab.portfolio.positions import PositionState


class ValuationMode(StrEnum):
    STRICT_VALUATION = "STRICT_VALUATION"
    LAST_KNOWN_INDICATIVE = "LAST_KNOWN_INDICATIVE"


@dataclass(frozen=True, slots=True)
class ValuationMark:
    price: Price
    timestamp_ns: TimestampNs
    source_reference: str

    def __post_init__(self) -> None:
        if not self.source_reference.strip():
            raise ValueError("valuation mark requires source provenance")


def mark_positions(
    positions: tuple[PositionState, ...],
    marks: dict[InstrumentId, ValuationMark],
    valuation_ts_ns: TimestampNs,
    mode: ValuationMode = ValuationMode.STRICT_VALUATION,
) -> tuple[PositionState, ...]:
    marked: list[PositionState] = []
    for position in positions:
        if position.quantity == 0:
            marked.append(
                replace(
                    position,
                    market_price=None,
                    valuation_timestamp_ns=valuation_ts_ns.value,
                    valuation_status="ZERO_POSITION",
                )
            )
            continue
        mark = marks.get(position.instrument_id)
        if mark is not None:
            if mark.timestamp_ns.value > valuation_ts_ns.value:
                raise ValuationError("valuation mark is from the future")
            if mark.timestamp_ns.value != valuation_ts_ns.value:
                status = (
                    "STALE_INDICATIVE"
                    if mode is ValuationMode.LAST_KNOWN_INDICATIVE
                    else "STALE"
                )
            else:
                status = "VALID"
            marked.append(
                replace(
                    position,
                    market_price=mark.price,
                    valuation_timestamp_ns=mark.timestamp_ns.value,
                    valuation_status=status,
                )
            )
            continue
        if mode is ValuationMode.LAST_KNOWN_INDICATIVE and position.market_price is not None:
            marked.append(replace(position, valuation_status="STALE_INDICATIVE"))
            continue
        raise ValuationError(f"missing required mark for {position.instrument_id}")
    return tuple(marked)
