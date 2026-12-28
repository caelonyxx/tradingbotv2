"""Stable event phases and explicit timestamp provenance labels."""

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class EventPhase(IntEnum):
    CONFIG_AND_REPLAY = 10
    INSTRUMENT_METADATA = 20
    BAR_CLOSE = 30
    DATA_QUALITY = 40
    FEATURE = 50
    SIGNAL = 60
    TARGET_PROPOSAL = 70
    RISK = 80
    BAR_OPEN = 90
    PRE_TRADE_VALUATION = 100
    EXECUTION_AND_LEDGER = 110
    POST_TRADE_VALUATION = 120
    CHECKPOINT = 130


class TimestampBasis(StrEnum):
    SOURCE = "SOURCE"
    SYSTEM = "SYSTEM"
    SIMULATED = "SIMULATED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class EventTimestampBasis:
    exchange: TimestampBasis
    receive: TimestampBasis
    ingest: TimestampBasis
    availability: TimestampBasis
    barrier: TimestampBasis
    decision: TimestampBasis = TimestampBasis.UNAVAILABLE
    send: TimestampBasis = TimestampBasis.UNAVAILABLE
    acknowledgement: TimestampBasis = TimestampBasis.UNAVAILABLE

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, TimestampBasis)
            for value in (
                self.exchange,
                self.receive,
                self.ingest,
                self.availability,
                self.barrier,
                self.decision,
                self.send,
                self.acknowledgement,
            )
        ):
            raise TypeError("all event timestamp bases must be TimestampBasis values")
