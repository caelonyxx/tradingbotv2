"""Independent direct-formula references for realized and EWMA volatility."""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence


def realized_log_return_volatility(log_returns: Sequence[float]) -> float:
    if len(log_returns) < 2 or any(not math.isfinite(value) for value in log_returns):
        raise ValueError("realized volatility requires at least two finite log returns")
    return statistics.stdev(log_returns)


def annualized_volatility(daily_volatility: float) -> float:
    if not math.isfinite(daily_volatility) or daily_volatility < 0:
        raise ValueError("daily volatility must be finite and nonnegative")
    return daily_volatility * math.sqrt(365.25)


def zero_mean_ewma_volatility(log_returns: Sequence[float], decay: float = 0.94) -> float:
    if len(log_returns) < 30:
        raise ValueError("zero-mean EWMA requires at least 30 consecutive returns")
    if not 0 < decay < 1 or any(not math.isfinite(value) for value in log_returns):
        raise ValueError("invalid EWMA decay or log return")
    variance = math.fsum(value * value for value in log_returns[:30]) / 30
    for value in log_returns[30:]:
        variance = decay * variance + (1 - decay) * value * value
    return math.sqrt(variance)


def prior_median_volatility_regime(
    prior_volatilities: Sequence[float], current_volatility: float
) -> str:
    if len(prior_volatilities) != 252:
        raise ValueError("volatility regime reference requires exactly 252 prior values")
    if any(not math.isfinite(value) or value < 0 for value in prior_volatilities):
        raise ValueError("prior volatility values must be finite and nonnegative")
    if not math.isfinite(current_volatility) or current_volatility < 0:
        raise ValueError("current volatility must be finite and nonnegative")
    return "HIGH" if current_volatility > statistics.median(prior_volatilities) else "NORMAL"
