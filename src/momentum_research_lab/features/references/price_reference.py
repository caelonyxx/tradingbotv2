"""Independent direct-formula references for price and momentum features."""

from __future__ import annotations

import math
from collections.abc import Sequence


def simple_return(previous_close: float, current_close: float) -> float:
    if not all(math.isfinite(value) and value > 0 for value in (previous_close, current_close)):
        raise ValueError("reference closes must be positive finite values")
    return current_close / previous_close - 1.0


def log_return(previous_close: float, current_close: float) -> float:
    if not all(math.isfinite(value) and value > 0 for value in (previous_close, current_close)):
        raise ValueError("reference closes must be positive finite values")
    return math.log(current_close) - math.log(previous_close)


def momentum(closes: Sequence[float], window: int) -> float:
    if window <= 0 or len(closes) != window + 1:
        raise ValueError("momentum reference requires exactly window + 1 closes")
    if any(not math.isfinite(value) or value <= 0 for value in closes):
        raise ValueError("momentum reference closes must be positive finite values")
    return closes[-1] / closes[0] - 1.0


def rolling_high(highs: Sequence[float], window: int = 90) -> float:
    if window <= 0 or len(highs) != window:
        raise ValueError("rolling-high reference requires exactly window observations")
    if any(not math.isfinite(value) or value <= 0 for value in highs):
        raise ValueError("rolling highs must be positive finite values")
    return max(highs)


def drawdown(close: float, rolling_high_value: float) -> float:
    if (
        not math.isfinite(close)
        or close <= 0
        or not math.isfinite(rolling_high_value)
        or rolling_high_value <= 0
    ):
        raise ValueError("drawdown reference inputs must be positive finite values")
    result = close / rolling_high_value - 1.0
    if result > 0:
        raise ValueError("current close cannot exceed current-inclusive rolling high")
    return result
