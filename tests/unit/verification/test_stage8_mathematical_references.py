"""Stage 8.1 independent mathematical and numerical verification."""

from __future__ import annotations

import math
import statistics
from decimal import Decimal

import pytest

from momentum_research_lab.computation import (
    EWMAMeanTreatment,
    EWMAVariance,
    RollingCovariance,
    RollingMean,
    RollingMinMax,
    RollingQuantile,
    RollingVariance,
    WelfordAccumulator,
)
from momentum_research_lab.domain.enums import MarketDataInterval, OrderSide
from momentum_research_lab.domain.identifiers import FillId, InstrumentId, OrderId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Currency, Money, Price, Quantity, TimestampNs
from momentum_research_lab.features.references import (
    price_reference,
    regime_reference,
    trend_reference,
    volatility_reference,
    volume_reference,
)
from momentum_research_lab.optimization.covariance import (
    CovarianceDiagnostics,
    CovarianceEstimate,
    CovarianceRegularization,
    MissingDataPolicy,
)
from momentum_research_lab.optimization.returns import ReturnConvention
from momentum_research_lab.optimization.risk import portfolio_risk_metrics
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.cost_basis import purchase_cost_basis, sale_cost_basis
from momentum_research_lab.portfolio.ledger import PortfolioLedger
from momentum_research_lab.portfolio.nav import calculate_nav
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.reconciliation import reconcile
from momentum_research_lab.portfolio.snapshots import build_snapshot
from momentum_research_lab.verification import references as ref


def test_all_stage5_feature_formula_references_match_independent_rederivation() -> None:
    closes = tuple(100.0 + 0.25 * index for index in range(101))
    for window in (7, 14, 28, 56, 90):
        expected = closes[window] / closes[0] - 1.0
        assert ref.close_momentum(closes[: window + 1]) == pytest.approx(expected)
        assert price_reference.momentum(closes[: window + 1], window) == pytest.approx(expected)

    previous, current = 101.25, 103.5
    assert price_reference.simple_return(previous, current) == pytest.approx(
        ref.simple_return(previous, current)
    )
    assert price_reference.log_return(previous, current) == pytest.approx(
        ref.log_return(previous, current)
    )

    returns = tuple(math.log(closes[index] / closes[index - 1]) for index in range(1, 62))
    daily_volatility = statistics.stdev(returns[-20:])
    assert volatility_reference.realized_log_return_volatility(returns[-20:]) == pytest.approx(
        ref.sample_volatility(returns[-20:])
    )
    assert volatility_reference.annualized_volatility(daily_volatility) == pytest.approx(
        ref.annualized_volatility(daily_volatility)
    )
    ewma_returns = returns[:34]
    assert volatility_reference.zero_mean_ewma_volatility(ewma_returns) == pytest.approx(
        ref.zero_mean_ewma_volatility(ewma_returns)
    )

    for window in (20, 50, 100):
        expected_sma = math.fsum(closes[-window:]) / window
        assert trend_reference.simple_moving_average(closes[-window:], window) == pytest.approx(
            ref.simple_moving_average(closes[-window:])
        )
        assert expected_sma == pytest.approx(ref.simple_moving_average(closes[-window:]))

    fast = ref.simple_moving_average(closes[-20:])
    slow = ref.simple_moving_average(closes[-50:])
    spread = fast / slow - 1.0
    assert trend_reference.sma_spread(fast, slow) == pytest.approx(ref.sma_spread(fast, slow))
    assert trend_reference.trend_regime(spread) == ref.trend_regime(spread)

    volumes = tuple(float(index * index + 1) for index in range(1, 61))
    assert volume_reference.log_quote_volume(100.0) == pytest.approx(ref.log_quote_volume(100.0))
    for window in (20, 30, 60):
        values = volumes[-window:]
        assert volume_reference.quote_volume_mean(values) == pytest.approx(
            ref.quote_volume_mean(values)
        )
        assert volume_reference.quote_volume_median(values) == pytest.approx(
            ref.quote_volume_median(values)
        )
    prior = volumes[:30]
    assert volume_reference.causal_quote_volume_zscore(prior, volumes[30]) == pytest.approx(
        ref.quote_volume_zscore(prior, volumes[30])
    )

    highs = tuple(100.0 + index for index in range(90))
    high = max(highs)
    assert price_reference.rolling_high(highs) == pytest.approx(ref.rolling_high(highs))
    assert price_reference.drawdown(175.0, high) == pytest.approx(ref.close_drawdown(175.0, high))

    prior_volatility = tuple(index / 1000 for index in range(252))
    current_volatility = 0.2
    assert volatility_reference.prior_median_volatility_regime(
        prior_volatility, current_volatility
    ) == ref.volatility_regime(prior_volatility, current_volatility)
    assert ref.momentum_regime(Decimal("100"), Decimal("101")) == "POSITIVE"
    assert ref.momentum_regime(Decimal("100"), Decimal("100")) == "NON_POSITIVE"
    assert regime_reference.combined_market_state("UP", "HIGH", "POSITIVE") == (
        ref.combined_market_state("UP", "HIGH", "POSITIVE")
    )


def test_stage4_rolling_and_expanding_operators_match_batch_references() -> None:
    values = (1.0, 2.0, 4.0, 8.0)
    rolling_mean = RollingMean(3)
    rolling_variance = RollingVariance(3, ddof=1)
    welford = WelfordAccumulator()
    for value in values[:3]:
        mean_result = rolling_mean.update(value)
        variance_result = rolling_variance.update(value)
        welford.update(value)
    assert mean_result.value == pytest.approx(statistics.fmean(values[:3]))
    assert variance_result.value == pytest.approx(statistics.variance(values[:3]))
    assert welford.mean == pytest.approx(statistics.fmean(values[:3]))
    assert welford.sample_variance == pytest.approx(statistics.variance(values[:3]))

    rolling_mean.update(values[3])
    rolling_variance.update(values[3])
    assert rolling_mean.current().value == pytest.approx(statistics.fmean(values[1:]))
    assert rolling_variance.current().value == pytest.approx(statistics.variance(values[1:]))

    pairs = ((1.0, 2.0), (2.0, 1.0), (3.0, 4.0))
    covariance = RollingCovariance(3, ddof=1)
    for x_value, y_value in pairs:
        result = covariance.update(x_value, y_value)
    x_values, y_values = tuple(pair[0] for pair in pairs), tuple(pair[1] for pair in pairs)
    x_mean, y_mean = statistics.fmean(x_values), statistics.fmean(y_values)
    expected_covariance = (
        math.fsum((x_value - x_mean) * (y_value - y_mean) for x_value, y_value in pairs) / 2
    )
    assert result.value == pytest.approx(expected_covariance)

    quantile = RollingQuantile(4, 0.5)
    extrema = RollingMinMax(4)
    for value in values:
        quantile_result = quantile.update(value)
        extrema_result = extrema.update(value)
    assert quantile_result.value == pytest.approx(statistics.median(values))
    assert extrema_result.value == (min(values), max(values))

    ewma = EWMAVariance(0.5, EWMAMeanTreatment.ZERO_MEAN)
    ewma.update(2.0)
    ewma.update(4.0)
    result = ewma.update(6.0)
    expected_variance = 0.5 * (0.5 * 4.0 + 0.5 * 16.0) + 0.5 * 36.0
    assert result.value == pytest.approx(expected_variance)


def test_stage6_decimal_cost_basis_and_nav_match_independent_conservation_model() -> None:
    quantity, basis, average = ref.purchase_cost_basis(
        Decimal("0"), Decimal("0"), Decimal("2"), Decimal("100"), Decimal("2")
    )
    actual = purchase_cost_basis(
        Decimal("0"), Decimal("0"), Decimal("2"), Decimal("100"), Decimal("2")
    )
    assert (actual.quantity, actual.cost_basis, actual.average_cost) == (quantity, basis, average)

    quantity, basis, average = ref.purchase_cost_basis(
        quantity, basis, Decimal("1"), Decimal("110"), Decimal("1")
    )
    actual = purchase_cost_basis(
        actual.quantity, actual.cost_basis, Decimal("1"), Decimal("110"), Decimal("1")
    )
    assert (actual.quantity, actual.cost_basis, actual.average_cost) == (quantity, basis, average)

    remaining, remaining_basis, realized = ref.sale_cost_basis(
        quantity, basis, Decimal("1"), Decimal("120"), Decimal("1")
    )
    sold = sale_cost_basis(quantity, basis, Decimal("1"), Decimal("120"), Decimal("1"))
    assert (sold.quantity, sold.cost_basis, sold.realized_pnl_delta) == (
        remaining,
        remaining_basis,
        realized,
    )

    usdt, btc = Currency("USDT"), Currency("BTC")
    position = PositionState(
        InstrumentId("BTCUSDT"),
        VenueId("BINANCE"),
        btc,
        usdt,
        quantity=remaining,
        cost_basis=remaining_basis,
        market_price=Price(Decimal("115")),
        valuation_timestamp_ns=10,
        valuation_status="VALID",
    )
    cash = CashState(usdt, Decimal("9806"))
    nav = calculate_nav(cash, (position,))
    independent_nav = ref.net_asset_value(Decimal("9806"), (Decimal("230"),))
    independent_unrealized_pnl = Decimal("230") - remaining_basis
    assert nav.inventory_value == Decimal("230")
    assert position.market_value - position.cost_basis == independent_unrealized_pnl
    assert nav.nav.amount == independent_nav == Decimal("10036")


def _covariance_estimate(matrix: tuple[tuple[float, ...], ...]) -> CovarianceEstimate:
    identifiers = (InstrumentId("BTCUSDT"), InstrumentId("ETHUSDT"))
    diagonal = tuple(matrix[index][index] for index in range(2))
    correlations = tuple(
        tuple(
            matrix[row][column] / math.sqrt(diagonal[row] * diagonal[column]) for column in range(2)
        )
        for row in range(2)
    )
    diagnostics = CovarianceDiagnostics(
        4,
        4,
        0,
        0,
        0,
        ((identifiers[0], 0), (identifiers[1], 0)),
        0.0,
        0.0,
        0.0,
        max(diagonal),
        2.0,
        True,
        False,
    )
    return CovarianceEstimate(
        identifiers,
        matrix,
        matrix,
        correlations,
        diagonal,
        4,
        TimestampNs(1),
        TimestampNs(4),
        ReturnConvention.SIMPLE,
        MarketDataInterval.ONE_DAY,
        MissingDataPolicy.COMPLETE_CASE,
        365,
        CovarianceRegularization.NONE,
        0.0,
        "a" * 64,
        ("b" * 64,),
        "c" * 64,
        diagnostics,
    )


def test_stage7_portfolio_risk_matches_independent_matrix_reference() -> None:
    matrix = ((0.04, 0.01), (0.01, 0.09))
    weights = (0.6, 0.4)
    variance, volatility, marginal, component = ref.portfolio_risk(weights, matrix)
    actual = portfolio_risk_metrics(weights, _covariance_estimate(matrix))
    assert actual.variance == pytest.approx(variance, rel=1e-12)
    assert actual.volatility == pytest.approx(volatility, rel=1e-12)
    assert actual.marginal_contributions == pytest.approx(marginal, rel=1e-12)
    assert actual.component_contributions == pytest.approx(component, rel=1e-12)
    assert math.fsum(actual.component_contributions or ()) == pytest.approx(volatility, rel=1e-12)

    expected_covariance = ref.sample_covariance(
        ((0.01, 0.02), (0.02, 0.01), (0.03, 0.04), (0.04, 0.03))
    )
    assert expected_covariance[0][0] == pytest.approx(statistics.variance((0.01, 0.02, 0.03, 0.04)))


def test_stage7_turnover_and_stage5_allocation_reference_invariants() -> None:
    assert ref.turnover_l1((0.5, 0.5, 0.0), (0.25, 0.5, 0.25)) == pytest.approx(0.5)
    weights = ref.equal_weight_long_only((1, None, 0, 1))
    assert weights == (Decimal("0.5"), Decimal(0), Decimal(0), Decimal("0.5"))
    assert sum(weights, Decimal(0)) == Decimal(1)
    assert ref.equal_weight_long_only((None, 0, -1)) == (Decimal(0), Decimal(0), Decimal(0))


@pytest.mark.parametrize(
    "call",
    [
        lambda: ref.simple_return(0.0, 1.0),
        lambda: ref.log_return(1.0, math.inf),
        lambda: ref.close_momentum((1.0,)),
        lambda: ref.sample_volatility((1.0,)),
        lambda: ref.annualized_volatility(-1.0),
        lambda: ref.zero_mean_ewma_volatility((1.0,), seed_count=30),
        lambda: ref.simple_moving_average(()),
        lambda: ref.sma_spread(0.0, 1.0),
        lambda: ref.trend_regime(math.nan),
        lambda: ref.log_quote_volume(-1.0),
        lambda: ref.quote_volume_mean(()),
        lambda: ref.quote_volume_median((-1.0,)),
        lambda: ref.quote_volume_zscore((1.0,) * 29, 2.0),
        lambda: ref.rolling_high((1.0,) * 89),
        lambda: ref.close_drawdown(2.0, 1.0),
        lambda: ref.volatility_regime((1.0,) * 251, 1.0),
        lambda: ref.momentum_regime(Decimal("0"), Decimal("1")),
        lambda: ref.combined_market_state("SIDEWAYS", "HIGH", "POSITIVE"),
        lambda: ref.sample_covariance(((1.0,),)),
        lambda: ref.portfolio_risk((1.0,), ()),
        lambda: ref.turnover_l1((1.0,), ()),
        lambda: ref.purchase_cost_basis(
            Decimal("0"), Decimal("0"), Decimal("0"), Decimal("1"), Decimal("0")
        ),
        lambda: ref.sale_cost_basis(
            Decimal("0"), Decimal("0"), Decimal("1"), Decimal("1"), Decimal("0")
        ),
        lambda: ref.net_asset_value(Decimal("1"), (Decimal("NaN"),)),
    ],
)
def test_independent_reference_models_fail_closed_on_invalid_inputs(call) -> None:
    with pytest.raises(ValueError):
        call()


def test_independent_reference_models_cover_degenerate_and_nonfinite_boundaries() -> None:
    with pytest.raises(ValueError, match="sample deviation is zero"):
        ref.quote_volume_zscore((1.0,) * 30, 2.0)
    with pytest.raises(ValueError, match="current volatility"):
        ref.volatility_regime((1.0,) * 252, -0.1)
    with pytest.raises(ValueError, match="unsupported volatility"):
        ref.combined_market_state("UP", "UNKNOWN", "POSITIVE")
    with pytest.raises(ValueError, match="unsupported momentum"):
        ref.combined_market_state("UP", "HIGH", "UNKNOWN")
    with pytest.raises(ValueError, match="rectangular"):
        ref.sample_covariance(((1.0, 2.0), (3.0,)))
    with pytest.raises(ValueError, match="risk inputs"):
        ref.portfolio_risk((math.nan,), ((1.0,),))
    with pytest.raises(ValueError, match="variance cannot be negative"):
        ref.portfolio_risk((1.0,), ((-1.0,),))
    assert ref.portfolio_risk((1.0,), ((0.0,),)) == (0.0, 0.0, None, None)
    with pytest.raises(ValueError, match="accounting inputs"):
        ref.purchase_cost_basis(
            Decimal("NaN"), Decimal("0"), Decimal("1"), Decimal("1"), Decimal("0")
        )
    with pytest.raises(ValueError, match="accounting inputs"):
        ref.sale_cost_basis(Decimal("NaN"), Decimal("1"), Decimal("1"), Decimal("1"), Decimal("0"))
    with pytest.raises(ValueError, match="sale price"):
        ref.sale_cost_basis(Decimal("1"), Decimal("1"), Decimal("1"), Decimal("0"), Decimal("0"))


def test_stage6_fill_to_ledger_reconciliation_matches_independent_decimal_model() -> None:
    usdt, btc = Currency("USDT"), Currency("BTC")
    instrument_id = InstrumentId("BINANCE:BTCUSDT")
    identity = InstrumentIdentity(
        instrument_id, VenueId("binance_spot"), "BTC/USDT", btc, usdt, "BTCUSDT"
    )
    account = PortfolioAccount(
        "stage8-reference-account",
        usdt,
        Money(Decimal("10000"), usdt),
        TimestampNs(1),
        "a" * 64,
    )
    ledger = PortfolioLedger(account)

    def apply(fill_id: str, side: OrderSide, quantity: str, price: str, fee: str, ts: int) -> None:
        ledger.apply_fill(
            Fill(
                FillId(fill_id),
                OrderId("stage8-reference-order"),
                instrument_id,
                side,
                Quantity(Decimal(quantity)),
                Price(Decimal(price)),
                Decimal(fee),
                usdt,
                TimestampNs(ts),
            ),
            identity,
            source_reference=f"stage8:{fill_id}",
        )

    expected_quantity, expected_basis, _ = ref.purchase_cost_basis(
        Decimal("0"), Decimal("0"), Decimal("2"), Decimal("100"), Decimal("2")
    )
    apply("stage8-buy", OrderSide.BUY, "2", "100", "2", 10)
    position = ledger.position(instrument_id)
    assert position is not None
    assert (position.quantity, position.cost_basis) == (expected_quantity, expected_basis)
    assert ledger.available_cash.amount == Decimal("9798")

    expected_quantity, expected_basis, expected_realized = ref.sale_cost_basis(
        expected_quantity, expected_basis, Decimal("1"), Decimal("120"), Decimal("1.2")
    )
    apply("stage8-partial-sale", OrderSide.SELL, "1", "120", "1.2", 11)
    position = ledger.position(instrument_id)
    assert position is not None
    assert (position.quantity, position.cost_basis) == (expected_quantity, expected_basis)
    assert ledger.state.realized_pnl == expected_realized == Decimal("17.8")
    assert ledger.available_cash.amount == Decimal("9916.8")

    expected_quantity, expected_basis, final_realized = ref.sale_cost_basis(
        expected_quantity, expected_basis, Decimal("1"), Decimal("90"), Decimal("0.9")
    )
    apply("stage8-final-sale", OrderSide.SELL, "1", "90", "0.9", 12)
    assert expected_quantity == expected_basis == Decimal("0")
    assert ledger.state.realized_pnl == expected_realized + final_realized == Decimal("5.9")
    assert ledger.state.total_fees == Decimal("4.1")
    assert ledger.available_cash.amount == Decimal("10005.9")

    snapshot = build_snapshot(account, ledger.state, TimestampNs(13), {})
    assert snapshot.nav.amount == ref.net_asset_value(Decimal("10005.9"), ())
    assert reconcile(account, ledger.state, snapshot, ledger.journal).passed


def test_stage8_numerical_stress_small_large_cancellation_and_singular_inputs() -> None:
    tiny_values = (1e-150, 2e-150, 3e-150)
    tiny_operator = RollingVariance(3, ddof=1)
    for value in tiny_values:
        result = tiny_operator.update(value)
    assert result.value == pytest.approx(1e-300, rel=1e-12, abs=1e-315)

    underflow_operator = RollingVariance(3, ddof=1)
    for value in (1e-200, 2e-200, 3e-200):
        underflow_result = underflow_operator.update(value)
    assert underflow_result.value == 0.0
    assert math.isfinite(float(underflow_result.value))
    # The true variance is 1e-400, below float64 representability and far
    # below the accepted absolute feature tolerance of 1e-14.

    large_offset = WelfordAccumulator()
    for value in (1e12 + 1.0, 1e12 + 2.0, 1e12 + 3.0):
        large_offset.update(value)
    assert large_offset.sample_variance == pytest.approx(1.0, abs=1e-12)

    cancellation = RollingMean(3)
    for value in (1e12 + 1.0, 1e12 + 2.0, 1e12 + 3.0):
        result = cancellation.update(value)
    assert result.value == pytest.approx(1e12 + 2.0, rel=1e-15)

    unstable = RollingVariance(2, ddof=1)
    unstable.update(1e308)
    assert unstable.update(-1e308).status.value == "NUMERICALLY_UNSTABLE"

    assert ref.log_return(1e-308, 1e308) == pytest.approx(math.log(1e308) - math.log(1e-308))
    with pytest.raises(ValueError, match="finite float64"):
        ref.simple_return(1e-308, 1e308)
    with pytest.raises(ValueError, match="finite float64"):
        ref.close_momentum((1e-308, 1e308))

    singular = ref.sample_covariance(((1.0, 2.0), (2.0, 4.0), (3.0, 6.0)))
    variance, volatility, marginal, component = ref.portfolio_risk((1.0, -0.5), singular)
    assert variance == pytest.approx(0.0, abs=1e-15)
    assert volatility == 0.0
    assert marginal is None and component is None

    ill_conditioned = ((1e-12, 0.0), (0.0, 1.0))
    _, ill_volatility, _, ill_component = ref.portfolio_risk((1.0, 1e-6), ill_conditioned)
    assert math.isfinite(ill_volatility)
    assert ill_component is not None
    with pytest.raises(ValueError, match="finite float64"):
        ref.sample_covariance(((1e308,), (-1e308,)))
    with pytest.raises(ValueError, match="not finite"):
        ref.portfolio_risk((1e308,), ((1e308,),))


def test_stage5_reference_edge_series_and_degenerate_feature_boundaries() -> None:
    constant = (100.0,) * 29
    increasing = tuple(100.0 + index for index in range(29))
    decreasing = tuple(100.0 - index for index in range(29))
    alternating = tuple(100.0 if index % 2 == 0 else 110.0 for index in range(29))
    assert ref.close_momentum(constant) == 0.0
    assert ref.close_momentum(increasing) > 0.0
    assert ref.close_momentum(decreasing) < 0.0
    assert ref.close_momentum(alternating) == pytest.approx(0.0)
    assert ref.close_momentum((1e-300, 1e-299)) == pytest.approx(9.0)
    assert ref.sample_volatility((0.01,) * 20) == 0.0
    assert ref.zero_mean_ewma_volatility((0.0,) * 30) == 0.0
    assert ref.simple_moving_average(constant) == 100.0
    assert ref.sma_spread(100.0, 100.0) == 0.0
    assert ref.trend_regime(0.0) == "FLAT"
    assert ref.log_quote_volume(0.0) == 0.0
    assert ref.quote_volume_mean((0.0,) * 30) == 0.0
    assert ref.quote_volume_median((0.0,) * 30) == 0.0
    assert ref.rolling_high((100.0,) * 90) == 100.0
    assert ref.close_drawdown(100.0, 100.0) == 0.0
    assert ref.volatility_regime((0.0,) * 252, 0.0) == "NORMAL"
    assert ref.momentum_regime(Decimal("100"), Decimal("99")) == "NON_POSITIVE"

    with pytest.raises(ValueError):
        ref.close_momentum((100.0,))
    with pytest.raises(ValueError):
        ref.close_momentum((100.0, math.nan, 102.0))
    with pytest.raises(ValueError):
        ref.simple_return(0.0, 100.0)
    with pytest.raises(ValueError):
        ref.log_return(-1.0, 100.0)
    with pytest.raises(ValueError):
        ref.sample_volatility((0.01, math.inf))
    with pytest.raises(ValueError):
        ref.simple_moving_average((100.0, math.nan))
    with pytest.raises(ValueError):
        ref.quote_volume_mean((0.0, -1.0))
    with pytest.raises(ValueError):
        ref.rolling_high((100.0,) * 89 + (math.nan,))
    with pytest.raises(ValueError):
        ref.close_drawdown(101.0, 100.0)
