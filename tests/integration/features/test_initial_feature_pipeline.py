"""End-to-end Stage 5 feature pipeline test on deterministic daily observations."""

from decimal import Decimal

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    EventId,
    InstrumentId,
    RunId,
    SourceId,
    VenueId,
)
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.primitives import Price, Quantity, TimestampNs
from momentum_research_lab.features.catalog import register_initial_feature_library
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.orchestration import FeatureOrchestrator
from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.features.validity import FeatureValidityStatus

DAY_NS = 86_400_000_000_000


def make_observation(day: int) -> FeatureObservation:
    close = Decimal(str(100 + day * 0.5 + (day % 5) * 0.1))
    high = close + Decimal("2")
    low = close - Decimal("2")
    quote_volume = Decimal(str(1000 + day * 3 + (day % 7) * 40))
    start = (day - 1) * DAY_NS
    end = day * DAY_NS
    available = end + 5
    instrument = InstrumentId("BTCUSDT")
    venue = VenueId("binance_spot")
    bar = DailyBar(
        instrument,
        venue,
        MarketDataInterval.ONE_DAY,
        TimestampNs(start),
        TimestampNs(end),
        TimestampNs(available),
        Price(close),
        Price(high),
        Price(low),
        Price(close),
        Quantity(Decimal("10")),
        SourceId("binance"),
        f"canonical-record-{day}",
        quote_volume=quote_volume,
    )
    context = FeatureContext(
        instrument,
        venue,
        MarketDataInterval.ONE_DAY,
        TimestampNs(end),
        TimestampNs(available),
        DatasetId("synthetic-daily"),
        DatasetRevisionId("synthetic-revision-1"),
        RunId("stage5-feature-integration"),
        EventId(f"bar-close-{day}"),
        "a" * 64,
        "1.0.0",
        "b" * 64,
        "numeric-v1",
        True,
    )
    return FeatureObservation(bar, context, f"canonical-record-{day}")


def test_full_feature_catalog_runs_causally_on_300_daily_bars() -> None:
    registry = FeatureRegistry()
    register_initial_feature_library(registry)
    engine = FeatureOrchestrator(registry)
    latest = None
    for day in range(1, 301):
        observation = make_observation(day)
        latest = engine.process(
            observation,
            computed_at_ns=observation.context.available_at_ns,
        )
    assert latest is not None
    results = {str(item.feature_id): item for item in latest.results}
    assert len(results) == 32
    assert all(item.validity.status is FeatureValidityStatus.VALID for item in results.values())
    assert results["price.simple_return.1d"].value is not None
    assert results["price.log_return.1d"].value is not None
    assert results["momentum.close_return.28d"].value is not None
    assert results["volatility.realized_log_return.20d"].value is not None
    assert results["volatility.realized_annualized.20d"].value is not None
    assert results["volatility.ewma_zero_mean.0_94"].value is not None
    assert results["trend.sma_spread.20_50"].value is not None
    assert results["volume.quote_log_zscore.30d"].value is not None
    assert results["drawdown.close_from_rolling_high.90d"].value <= 0
    assert results["regime.volatility.rv20_vs_prior252_median"].value in {"HIGH", "NORMAL"}
    assert results["regime.market_state.daily"].value in {
        "UP_NORMAL_POSITIVE",
        "UP_NORMAL_NON_POSITIVE",
        "UP_HIGH_POSITIVE",
        "UP_HIGH_NON_POSITIVE",
        "DOWN_NORMAL_POSITIVE",
        "DOWN_NORMAL_NON_POSITIVE",
        "DOWN_HIGH_POSITIVE",
        "DOWN_HIGH_NON_POSITIVE",
        "FLAT_NORMAL_POSITIVE",
        "FLAT_NORMAL_NON_POSITIVE",
        "FLAT_HIGH_POSITIVE",
        "FLAT_HIGH_NON_POSITIVE",
    }
