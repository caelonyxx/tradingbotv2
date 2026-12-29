"""Independent scalar mathematical references for Stage 8 verification.

These functions intentionally consume primitive values and do not import production
feature, computation, accounting, covariance, or risk implementations.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from decimal import ROUND_DOWN, Decimal, localcontext


def _finite(values: Sequence[float]) -> bool:
    return all(math.isfinite(value) for value in values)


def simple_return(previous_close: float, current_close: float) -> float:
    if not _finite((previous_close, current_close)) or min(previous_close, current_close) <= 0:
        raise ValueError("closes must be positive and finite")
    result = current_close / previous_close - 1.0
    if not math.isfinite(result):
        raise ValueError("simple return is not representable as finite float64")
    return result


def log_return(previous_close: float, current_close: float) -> float:
    if not _finite((previous_close, current_close)) or min(previous_close, current_close) <= 0:
        raise ValueError("closes must be positive and finite")
    result = math.log(current_close) - math.log(previous_close)
    if not math.isfinite(result):
        raise ValueError("log return is not representable as finite float64")
    return result


def close_momentum(closes: Sequence[float]) -> float:
    if len(closes) < 2 or not _finite(closes) or min(closes) <= 0:
        raise ValueError("momentum requires at least two positive finite closes")
    result = closes[-1] / closes[0] - 1.0
    if not math.isfinite(result):
        raise ValueError("momentum is not representable as finite float64")
    return result


def sample_volatility(log_returns: Sequence[float]) -> float:
    if len(log_returns) < 2 or not _finite(log_returns):
        raise ValueError("sample volatility requires at least two finite returns")
    return statistics.stdev(log_returns)


def annualized_volatility(daily_volatility: float, periods_per_year: float = 365.25) -> float:
    if (
        not _finite((daily_volatility, periods_per_year))
        or daily_volatility < 0
        or periods_per_year <= 0
    ):
        raise ValueError("volatility and annualization factor must be finite and valid")
    result = daily_volatility * math.sqrt(periods_per_year)
    if not math.isfinite(result):
        raise ValueError("annualized volatility is not representable as finite float64")
    return result


def zero_mean_ewma_volatility(
    log_returns: Sequence[float], decay: float = 0.94, seed_count: int = 30
) -> float:
    if (
        len(log_returns) < seed_count
        or seed_count <= 0
        or not 0 <= decay < 1
        or not _finite(log_returns)
    ):
        raise ValueError("EWMA requires a valid decay and complete finite seed")
    variance = math.fsum(value * value for value in log_returns[:seed_count]) / seed_count
    for value in log_returns[seed_count:]:
        variance = decay * variance + (1.0 - decay) * value * value
        if not math.isfinite(variance):
            raise ValueError("EWMA variance is not representable as finite float64")
    return math.sqrt(variance)


def simple_moving_average(values: Sequence[float]) -> float:
    if not values or not _finite(values):
        raise ValueError("SMA requires finite observations")
    return math.fsum(values) / len(values)


def sma_spread(fast: float, slow: float) -> float:
    if not _finite((fast, slow)) or fast <= 0 or slow <= 0:
        raise ValueError("SMA inputs must be positive and finite")
    return fast / slow - 1.0


def trend_regime(spread: float) -> str:
    if not math.isfinite(spread):
        raise ValueError("trend spread must be finite")
    return "UP" if spread > 0 else "DOWN" if spread < 0 else "FLAT"


def log_quote_volume(volume: float) -> float:
    if not math.isfinite(volume) or volume < 0:
        raise ValueError("quote volume must be finite and nonnegative")
    return math.log1p(volume)


def quote_volume_mean(values: Sequence[float]) -> float:
    if not values or not _finite(values) or min(values) < 0:
        raise ValueError("quote volumes must be finite and nonnegative")
    return math.fsum(values) / len(values)


def quote_volume_median(values: Sequence[float]) -> float:
    if not values or not _finite(values) or min(values) < 0:
        raise ValueError("quote volumes must be finite and nonnegative")
    return statistics.median(values)


def quote_volume_zscore(previous: Sequence[float], current: float) -> float:
    if len(previous) != 30:
        raise ValueError("volume anomaly requires exactly 30 prior observations")
    transformed = tuple(math.log1p(value) for value in previous)
    current_value = log_quote_volume(current)
    deviation = statistics.stdev(transformed)
    if deviation == 0:
        raise ValueError("prior volume sample deviation is zero")
    return (current_value - statistics.mean(transformed)) / deviation


def rolling_high(highs: Sequence[float]) -> float:
    if len(highs) != 90 or not _finite(highs) or min(highs) <= 0:
        raise ValueError("rolling high requires 90 positive finite highs")
    return max(highs)


def close_drawdown(close: float, high: float) -> float:
    if not _finite((close, high)) or close <= 0 or high <= 0 or close > high:
        raise ValueError("drawdown requires positive close not above rolling high")
    return close / high - 1.0


def volatility_regime(prior: Sequence[float], current: float) -> str:
    if len(prior) != 252 or not _finite(prior) or min(prior) < 0:
        raise ValueError("volatility regime requires 252 finite nonnegative prior values")
    if not math.isfinite(current) or current < 0:
        raise ValueError("current volatility must be finite and nonnegative")
    return "HIGH" if current > statistics.median(prior) else "NORMAL"


def momentum_regime(previous_close: Decimal, current_close: Decimal) -> str:
    if (
        not previous_close.is_finite()
        or not current_close.is_finite()
        or previous_close <= 0
        or current_close <= 0
    ):
        raise ValueError("momentum closes must be positive and finite")
    return "POSITIVE" if current_close > previous_close else "NON_POSITIVE"


def combined_market_state(trend: str, volatility: str, momentum: str) -> str:
    if trend not in {"UP", "DOWN", "FLAT"}:
        raise ValueError("unsupported trend regime")
    if volatility not in {"HIGH", "NORMAL"}:
        raise ValueError("unsupported volatility regime")
    if momentum not in {"POSITIVE", "NON_POSITIVE"}:
        raise ValueError("unsupported momentum regime")
    return f"{trend}_{volatility}_{momentum}"


def sample_covariance(rows: Sequence[Sequence[float]]) -> tuple[tuple[float, ...], ...]:
    if len(rows) < 2:
        raise ValueError("sample covariance requires at least two rows")
    width = len(rows[0])
    if width == 0 or any(len(row) != width for row in rows) or any(
        not _finite(row) for row in rows
    ):
        raise ValueError("covariance rows must be rectangular and finite")
    means = tuple(math.fsum(row[column] for row in rows) / len(rows) for column in range(width))
    denominator = len(rows) - 1
    matrix = tuple(
        tuple(
            math.fsum(
                (row[left] - means[left]) * (row[right] - means[right]) for row in rows
            )
            / denominator
            for right in range(width)
        )
        for left in range(width)
    )
    if any(not _finite(row) for row in matrix):
        raise ValueError("sample covariance is not representable as finite float64")
    return matrix


def portfolio_risk(
    weights: Sequence[float], covariance: Sequence[Sequence[float]]
) -> tuple[float, float, tuple[float, ...] | None, tuple[float, ...] | None]:
    size = len(weights)
    if size == 0 or len(covariance) != size or any(len(row) != size for row in covariance):
        raise ValueError("risk dimensions must agree and be nonempty")
    if not _finite(weights) or any(not _finite(row) for row in covariance):
        raise ValueError("risk inputs must be finite")
    try:
        sigma_w = tuple(
            math.fsum(covariance[row][column] * weights[column] for column in range(size))
            for row in range(size)
        )
        variance = math.fsum(weights[index] * sigma_w[index] for index in range(size))
    except OverflowError as exc:
        raise ValueError("portfolio risk calculation overflowed") from exc
    if not _finite(sigma_w) or not math.isfinite(variance):
        raise ValueError("portfolio risk calculation is not finite")
    if variance < 0:
        raise ValueError("portfolio variance cannot be negative")
    volatility = math.sqrt(variance)
    if volatility == 0:
        return variance, volatility, None, None
    marginal = tuple(value / volatility for value in sigma_w)
    component = tuple(weights[index] * marginal[index] for index in range(size))
    return variance, volatility, marginal, component


def turnover_l1(current: Sequence[float], target: Sequence[float]) -> float:
    if len(current) != len(target) or not _finite(current) or not _finite(target):
        raise ValueError("turnover vectors must be finite and equal length")
    return math.fsum(abs(new - old) for old, new in zip(current, target, strict=True))


def equal_weight_long_only(signs: Sequence[int | None]) -> tuple[Decimal, ...]:
    long_count = sum(sign == 1 for sign in signs)
    if long_count == 0:
        return tuple(Decimal(0) for _ in signs)
    with localcontext() as context:
        context.prec = 34
        unit = (Decimal(1) / Decimal(long_count)).quantize(
            Decimal("0.000000000001"), rounding=ROUND_DOWN
        )
    return tuple(unit if sign == 1 else Decimal(0) for sign in signs)


def purchase_cost_basis(
    old_quantity: Decimal, old_basis: Decimal, quantity: Decimal, price: Decimal, fee: Decimal
) -> tuple[Decimal, Decimal, Decimal]:
    if any(not value.is_finite() for value in (old_quantity, old_basis, quantity, price, fee)):
        raise ValueError("accounting inputs must be finite")
    if min(old_quantity, old_basis, fee) < 0 or quantity <= 0 or price <= 0:
        raise ValueError("purchase inputs are outside their valid domain")
    with localcontext() as context:
        context.prec = 34
        total_quantity = old_quantity + quantity
        total_basis = old_basis + quantity * price + fee
        return total_quantity, total_basis, total_basis / total_quantity


def sale_cost_basis(
    old_quantity: Decimal, old_basis: Decimal, quantity: Decimal, price: Decimal, fee: Decimal
) -> tuple[Decimal, Decimal, Decimal]:
    if any(not value.is_finite() for value in (old_quantity, old_basis, quantity, price, fee)):
        raise ValueError("accounting inputs must be finite")
    if old_quantity <= 0 or quantity <= 0 or quantity > old_quantity or min(old_basis, fee) < 0:
        raise ValueError("sale inputs are outside their valid domain")
    if price <= 0:
        raise ValueError("sale price must be positive")
    with localcontext() as context:
        context.prec = 34
        released_basis = (
            old_basis if quantity == old_quantity else old_basis * quantity / old_quantity
        )
        remaining_quantity = old_quantity - quantity
        remaining_basis = old_basis - released_basis
        realized = quantity * price - fee - released_basis
        return remaining_quantity, remaining_basis, realized


def net_asset_value(cash: Decimal, marked_positions: Sequence[Decimal]) -> Decimal:
    if not cash.is_finite() or any(not value.is_finite() for value in marked_positions):
        raise ValueError("NAV inputs must be finite")
    return cash + sum(marked_positions, Decimal(0))
