"""Feature catalog registration and dependency graph integration tests."""

from momentum_research_lab.features.catalog import register_initial_feature_library
from momentum_research_lab.features.dependency_graph import FeatureDependencyGraph
from momentum_research_lab.features.registry import FeatureRegistry


def test_initial_feature_catalog_registers_all_required_feature_instances() -> None:
    registry = FeatureRegistry()
    snapshot = register_initial_feature_library(registry)
    identifiers = {str(item.feature_id) for item in registry.all()}
    assert len(identifiers) == 32
    assert {
        "price.simple_return.1d",
        "price.log_return.1d",
        "momentum.close_return.7d",
        "momentum.close_return.14d",
        "momentum.close_return.28d",
        "momentum.close_return.56d",
        "momentum.close_return.90d",
        "volatility.realized_log_return.20d",
        "volatility.realized_log_return.30d",
        "volatility.realized_log_return.60d",
        "volatility.realized_annualized.20d",
        "volatility.realized_annualized.30d",
        "volatility.realized_annualized.60d",
        "volatility.ewma_zero_mean.0_94",
        "trend.sma.close.20d",
        "trend.sma.close.50d",
        "trend.sma.close.100d",
        "trend.sma_spread.20_50",
        "regime.trend.20_50",
        "volume.quote_log.1d",
        "volume.quote_mean.20d",
        "volume.quote_mean.30d",
        "volume.quote_mean.60d",
        "volume.quote_median.20d",
        "volume.quote_median.30d",
        "volume.quote_median.60d",
        "volume.quote_log_zscore.30d",
        "price.high.rolling_max.90d",
        "drawdown.close_from_rolling_high.90d",
        "regime.volatility.rv20_vs_prior252_median",
        "regime.momentum.28",
        "regime.market_state.daily",
    } == identifiers
    graph = FeatureDependencyGraph(registry.all())
    assert len(graph.ordered) == 32
    assert snapshot.digest


def test_initial_feature_catalog_rejects_unsupported_fixed_profiles() -> None:
    from decimal import Decimal

    from momentum_research_lab.config.models import FeatureLibraryConfig

    registry = FeatureRegistry()
    config = FeatureLibraryConfig(ewma_decay=Decimal("0.95"))
    try:
        register_initial_feature_library(registry, config)
    except ValueError as error:
        assert "EWMA profile is fixed" in str(error)
    else:
        raise AssertionError("unsupported EWMA profile must be rejected")


def test_initial_feature_catalog_rejects_nonbaseline_volume_and_regime_windows() -> None:
    from momentum_research_lab.config.models import FeatureLibraryConfig

    cases = (
        (FeatureLibraryConfig(volume_zscore_window=20), "volume anomaly profile"),
        (FeatureLibraryConfig(drawdown_window=60), "rolling drawdown profile"),
        (FeatureLibraryConfig(volatility_regime_window=126), "volatility regime profile"),
    )
    for config, expected in cases:
        try:
            register_initial_feature_library(FeatureRegistry(), config)
        except ValueError as error:
            assert expected in str(error)
        else:
            raise AssertionError(f"unsupported profile should fail: {expected}")
