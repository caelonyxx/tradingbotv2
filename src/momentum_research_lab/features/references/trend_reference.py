"""Independent direct-formula references for trend features."""

from __future__ import annotations

import math
from collections.abc import Sequence


def simple_moving_average(closes: Sequence[float], window: int) -> float:
    if window <= 0 or len(closes) != window:
        raise ValueError("SMA reference requires exactly window closes")
    if any(not math.isfinite(value) or value <= 0 for value in closes):
        raise ValueError("SMA closes must be positive finite values")
    return math.fsum(closes) / window


def sma_spread(fast_sma: float, slow_sma: float) -> float:
    if not math.isfinite(fast_sma) or not math.isfinite(slow_sma) or fast_sma <= 0 or slow_sma <= 0:
        raise ValueError("SMA spread inputs must be positive finite values")
    return fast_sma / slow_sma - 1.0


def trend_regime(spread: float) -> str:
    if not math.isfinite(spread):
        raise ValueError("trend spread must be finite")
    return "UP" if spread > 0 else "DOWN" if spread < 0 else "FLAT"
