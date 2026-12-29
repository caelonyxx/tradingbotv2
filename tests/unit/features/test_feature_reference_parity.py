"""Independent direct-formula reference tests for the Stage 5 feature catalog."""

import math
import statistics

import pytest

from momentum_research_lab.features.references.price_reference import (
    drawdown,
    log_return,
    momentum,
    rolling_high,
    simple_return,
)
from momentum_research_lab.features.references.regime_reference import combined_market_state
from momentum_research_lab.features.references.trend_reference import (
    simple_moving_average,
    sma_spread,
    trend_regime,
)
from momentum_research_lab.features.references.volatility_reference import (
    annualized_volatility,
    prior_median_volatility_regime,
    realized_log_return_volatility,
    zero_mean_ewma_volatility,
)
from momentum_research_lab.features.references.volume_reference import (
    causal_quote_volume_zscore,
    log_quote_volume,
    quote_volume_mean,
    quote_volume_median,
)


def test_price_reference_formulas_and_domains() -> None:
    assert simple_return(100.0, 105.0) == pytest.approx(0.05)
    assert log_return(100.0, 105.0) == pytest.approx(math.log1p(0.05))
    assert momentum([100.0] * 28 + [110.0], 28) == pytest.approx(0.1)
    assert rolling_high([1.0, 3.0, 2.0], 3) == 3.0
    assert drawdown(2.0, 3.0) == pytest.approx(-1 / 3)
    with pytest.raises(ValueError):
        momentum([100.0], 28)
    with pytest.raises(ValueError):
        simple_return(0.0, 1.0)
    with pytest.raises(ValueError):
        rolling_high([1.0, math.inf], 2)
    with pytest.raises(ValueError):
        drawdown(4.0, 3.0)


def test_volatility_reference_formulas_and_domains() -> None:
    returns = [0.01, -0.02, 0.03, -0.01]
    assert realized_log_return_volatility(returns) == pytest.approx(statistics.stdev(returns))
    assert annualized_volatility(0.2) == pytest.approx(0.2 * math.sqrt(365.25))
    initial = math.fsum(value * value for value in returns[:30]) / 30 if len(returns) >= 30 else None
    full_returns = [0.001 * ((index % 7) - 3) for index in range(31)]
    variance = math.fsum(value * value for value in full_returns[:30]) / 30
    variance = 0.94 * variance + 0.06 * full_returns[30] ** 2
    assert zero_mean_ewma_volatility(full_returns) == pytest.approx(math.sqrt(variance))
    assert prior_median_volatility_regime(list(map(float, range(1, 253))), 127.0) == "HIGH"
    with pytest.raises(ValueError):
        realized_log_return_volatility([1.0])
    with pytest.raises(ValueError):
        annualized_volatility(-1.0)
    with pytest.raises(ValueError):
        zero_mean_ewma_volatility([0.1] * 29)
    with pytest.raises(ValueError):
        prior_median_volatility_regime([1.0] * 251, 1.0)


def test_trend_reference_formulas_and_domains() -> None:
    assert simple_moving_average([1.0, 2.0, 3.0], 3) == 2.0
    assert sma_spread(110.0, 100.0) == pytest.approx(0.1)
    assert trend_regime(0.1) == "UP"
    assert trend_regime(-0.1) == "DOWN"
    assert trend_regime(0.0) == "FLAT"
    with pytest.raises(ValueError):
        simple_moving_average([1.0], 2)
    with pytest.raises(ValueError):
        sma_spread(0.0, 1.0)
    with pytest.raises(ValueError):
        trend_regime(math.nan)


def test_volume_reference_formulas_and_domains() -> None:
    previous = [float(value) for value in range(1, 31)]
    assert log_quote_volume(1000.0) == pytest.approx(math.log1p(1000.0))
    assert quote_volume_mean([1.0, 2.0, 3.0]) == 2.0
    assert quote_volume_median([1.0, 2.0, 3.0, 4.0]) == 2.5
    assert math.isfinite(causal_quote_volume_zscore(previous, 1000.0))
    with pytest.raises(ValueError):
        log_quote_volume(-1.0)
    with pytest.raises(ValueError):
        quote_volume_mean([])
    with pytest.raises(ValueError):
        quote_volume_median([math.inf])
    with pytest.raises(ValueError):
        causal_quote_volume_zscore(previous[:29], 1000.0)
    with pytest.raises(ValueError):
        causal_quote_volume_zscore([1.0] * 30, 1000.0)


def test_combined_regime_reference_validates_categories() -> None:
    assert combined_market_state("UP", "HIGH", "POSITIVE") == "UP_HIGH_POSITIVE"
    with pytest.raises(ValueError):
        combined_market_state("SIDEWAYS", "HIGH", "POSITIVE")
    with pytest.raises(ValueError):
        combined_market_state("UP", "MEDIUM", "POSITIVE")
    with pytest.raises(ValueError):
        combined_market_state("UP", "HIGH", "UNKNOWN")
