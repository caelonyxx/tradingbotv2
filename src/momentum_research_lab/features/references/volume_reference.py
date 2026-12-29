"""Independent direct-formula references for quote-volume features."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence


def log_quote_volume(quote_volume: float) -> float:
    if not math.isfinite(quote_volume) or quote_volume < 0:
        raise ValueError("quote volume must be finite and nonnegative")
    return math.log1p(quote_volume)


def quote_volume_mean(values: Sequence[float]) -> float:
    if not values or any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("quote-volume mean requires finite nonnegative observations")
    return math.fsum(values) / len(values)


def quote_volume_median(values: Sequence[float]) -> float:
    if not values or any(not math.isfinite(value) or value < 0 for value in values):
        raise ValueError("quote-volume median requires finite nonnegative observations")
    return statistics.median(values)


def causal_quote_volume_zscore(previous_volumes: Sequence[float], current_volume: float) -> float:
    if len(previous_volumes) != 30:
        raise ValueError("causal volume anomaly requires exactly 30 prior observations")
    previous = [log_quote_volume(value) for value in previous_volumes]
    current = log_quote_volume(current_volume)
    deviation = statistics.stdev(previous)
    if deviation == 0:
        raise ValueError("prior quote-volume sample deviation is zero")
    return (current - statistics.mean(previous)) / deviation
