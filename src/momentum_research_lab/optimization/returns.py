"""Causal simple/logarithmic return estimation from adjusted price observations."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite, log

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.covariance import ReturnObservation


@dataclass(frozen=True, slots=True)
class PriceObservation:
    """One adjusted price observation with explicit period and source revision."""

    instrument_id: InstrumentId
    period_index: int
    observed_at: TimestampNs
    available_at: TimestampNs
    price: float
    source_revision_id: str

    def __post_init__(self) -> None:
        if isinstance(self.period_index, bool) or not isinstance(self.period_index, int):
            raise TypeError("price period_index must be an integer")
        if self.period_index < 0:
            raise ValueError("price period_index must be nonnegative")
        if isinstance(self.price, bool) or not isfinite(self.price) or self.price <= 0:
            raise ValueError("adjusted price must be finite and positive")
        if self.available_at.value < self.observed_at.value:
            raise ValueError("price availability cannot precede its observation")
        if len(self.source_revision_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.source_revision_id
        ):
            raise ValueError("price source revision must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class ReturnEstimatorConfig:
    """Explicit return convention, lookback window, and decision-time boundary."""

    window_start: TimestampNs
    window_end: TimestampNs
    decision_timestamp: TimestampNs
    return_convention: str

    def __post_init__(self) -> None:
        if self.window_start.value > self.window_end.value:
            raise ValueError("return window start must not exceed its end")
        if self.window_end.value > self.decision_timestamp.value:
            raise ValueError("return window cannot end after the decision timestamp")
        if self.return_convention not in {"SIMPLE", "LOG"}:
            raise ValueError("return convention must be explicitly SIMPLE or LOG")


def estimate_returns(
    prices: tuple[PriceObservation, ...],
    config: ReturnEstimatorConfig,
) -> tuple[ReturnObservation, ...]:
    """Estimate returns only between adjacent, explicitly indexed price periods.

    A missing period is not bridged. The caller must supply adjusted prices and
    stable period indices from its upstream data contract. Return availability is
    the later availability time of the two prices used in the calculation.
    """
    by_instrument: dict[InstrumentId, list[PriceObservation]] = {}
    seen_periods: set[tuple[InstrumentId, int]] = set()
    seen_timestamps: set[tuple[InstrumentId, int]] = set()
    for item in prices:
        if item.observed_at.value > config.decision_timestamp.value:
            raise ValueError("future price observation cannot enter return estimation")
        if item.available_at.value > config.decision_timestamp.value:
            raise ValueError("price observation was unavailable at the decision timestamp")
        period_key = (item.instrument_id, item.period_index)
        if period_key in seen_periods:
            raise ValueError("duplicate instrument price period")
        seen_periods.add(period_key)
        timestamp_key = (item.instrument_id, item.observed_at.value)
        if timestamp_key in seen_timestamps:
            raise ValueError("duplicate instrument price timestamp")
        seen_timestamps.add(timestamp_key)
        by_instrument.setdefault(item.instrument_id, []).append(item)

    result: list[ReturnObservation] = []
    for instrument_id in sorted(by_instrument, key=str):
        series = sorted(by_instrument[instrument_id], key=lambda item: item.period_index)
        for previous, current in zip(series, series[1:], strict=False):
            if current.period_index != previous.period_index + 1:
                continue
            if not (
                config.window_start.value
                <= current.observed_at.value
                <= config.window_end.value
            ):
                continue
            ratio = current.price / previous.price
            value = ratio - 1.0 if config.return_convention == "SIMPLE" else log(ratio)
            result.append(
                ReturnObservation(
                    instrument_id,
                    current.observed_at,
                    TimestampNs(max(previous.available_at.value, current.available_at.value)),
                    value,
                )
            )
    return tuple(sorted(result, key=lambda item: (item.observed_at.value, str(item.instrument_id))))
