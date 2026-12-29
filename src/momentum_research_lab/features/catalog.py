"""Explicit registration of the initial Stage 5 quantitative feature library."""

from decimal import Decimal

from momentum_research_lab.config.models import FeatureLibraryConfig
from momentum_research_lab.features.base import Feature
from momentum_research_lab.features.parameters import FeatureParameterSchema
from momentum_research_lab.features.price.drawdown import (
    RollingDrawdownFeature,
    create_rolling_high_feature,
)
from momentum_research_lab.features.price.momentum import Momentum28Feature, MomentumWindowFeature
from momentum_research_lab.features.price.returns import DailyCloseReturnFeature
from momentum_research_lab.features.regime.combined import (
    CombinedMarketStateFeature,
    MomentumRegimeFeature,
    VolatilityRegimeFeature,
)
from momentum_research_lab.features.registry import FeatureRegistry, FeatureRegistrySnapshot
from momentum_research_lab.features.trend.moving_averages import (
    TrendRegimeFeature,
    TrendSpreadFeature,
    create_sma_feature,
)
from momentum_research_lab.features.volatility.ewma import ZeroMeanEWMAVolatilityFeature
from momentum_research_lab.features.volatility.realized import (
    AnnualizedRealizedVolatilityFeature,
    RealizedVolatilityFeature,
)
from momentum_research_lab.features.volume.quote_volume import (
    QuoteLogVolumeFeature,
    QuoteVolumeAnomalyFeature,
    create_quote_mean_feature,
    create_quote_median_feature,
)


def register_initial_feature_library(
    registry: FeatureRegistry,
    config: FeatureLibraryConfig | None = None,
) -> FeatureRegistrySnapshot:
    """Register every explicitly specified initial feature; never auto-register on import."""
    settings = config or FeatureLibraryConfig()
    if settings.ewma_decay != Decimal("0.94") or settings.ewma_initialization_count != 30:
        raise ValueError("initial EWMA profile is fixed at decay 0.94 and 30-return seed")
    if settings.volume_zscore_window != 30:
        raise ValueError("initial causal quote-volume anomaly profile is fixed at 30 days")
    if settings.drawdown_window != 90:
        raise ValueError("initial rolling drawdown profile is fixed at 90 days")
    if settings.volatility_regime_window != 252:
        raise ValueError(
            "initial volatility regime profile is fixed at 252 prior RV20 observations"
        )

    features: list[Feature] = [
        DailyCloseReturnFeature(logarithmic=False),
        DailyCloseReturnFeature(logarithmic=True),
    ]
    for window in settings.momentum_windows:
        features.append(
            Momentum28Feature() if window == 28 else MomentumWindowFeature(window)
        )
    for window in settings.realized_volatility_windows:
        features.append(RealizedVolatilityFeature(window))
        features.append(AnnualizedRealizedVolatilityFeature(window))
    features.append(ZeroMeanEWMAVolatilityFeature())
    for window in settings.sma_windows:
        features.append(create_sma_feature(window))
    features.extend(
        (
            TrendSpreadFeature(),
            TrendRegimeFeature(),
            QuoteLogVolumeFeature(),
        )
    )
    for window in settings.volume_windows:
        features.append(create_quote_mean_feature(window))
        features.append(create_quote_median_feature(window))
    features.extend(
        (
            QuoteVolumeAnomalyFeature(),
            create_rolling_high_feature(),
            RollingDrawdownFeature(),
            VolatilityRegimeFeature(),
            MomentumRegimeFeature(),
            CombinedMarketStateFeature(),
        )
    )
    schema = FeatureParameterSchema()
    for feature in features:
        registry.register(feature, schema)
    return registry.snapshot()
