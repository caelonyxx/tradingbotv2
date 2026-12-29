"""Adversarial numerical, snapshot and validity tests for the feature library."""

from __future__ import annotations

from collections import deque
from decimal import Decimal
import math

import pytest

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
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
from momentum_research_lab.features.base import FeatureStateSnapshot
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureCategory, FeatureValueType
from momentum_research_lab.features.operator_features import RollingMarketFieldFeature
from momentum_research_lab.features.price.drawdown import RollingDrawdownFeature
from momentum_research_lab.features.price.momentum import MomentumWindowFeature
from momentum_research_lab.features.price.returns import DailyCloseReturnFeature
from momentum_research_lab.features.regime.combined import (
    CombinedMarketStateFeature,
    MomentumRegimeFeature,
    VolatilityRegimeFeature,
)
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.features.volatility.ewma import ZeroMeanEWMAVolatilityFeature
from momentum_research_lab.features.volatility.realized import RealizedVolatilityFeature
from momentum_research_lab.features.volume.quote_volume import QuoteVolumeAnomalyFeature
from momentum_research_lab.features.window_state import OperatorWindowState, PriceWindowState

DAY_NS = 86_400_000_000_000


def obs(day: int, close: str = "100", quote_volume: str = "1000") -> FeatureObservation:
    value = Decimal(close)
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
        Price(value),
        Price(value),
        Price(value),
        Price(value),
        Quantity(Decimal("10")),
        SourceId("binance"),
        f"source-{day}",
        quote_volume=Decimal(quote_volume),
    )
    context = FeatureContext(
        instrument,
        venue,
        MarketDataInterval.ONE_DAY,
        TimestampNs(end),
        TimestampNs(available),
        DatasetId("daily"),
        DatasetRevisionId("revision-a"),
        RunId("edge-run"),
        EventId(f"event-{day}"),
        "a" * 64,
        "1.0.0",
        "b" * 64,
        "numeric-v1",
        True,
    )
    return FeatureObservation(bar, context, f"source-{day}")


def dep(item: FeatureObservation, feature_id: str, value, *, exact_sign=None) -> FeatureResult:
    return FeatureResult.create(
        feature_id=FeatureId(feature_id),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=value,
        value_type=(
            FeatureValueType.CATEGORICAL
            if isinstance(value, str)
            else FeatureValueType.NUMERIC
        ),
        unit="test",
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=1,
        warmup_required=1,
        warmup_observed=1,
        exact_sign=exact_sign,
    )


@pytest.mark.parametrize("feature", [DailyCloseReturnFeature(), MomentumWindowFeature(7)])
def test_price_return_and_momentum_reject_missing_dependencies_and_state(feature) -> None:
    item = obs(1)
    with pytest.raises(ValueError, match="no feature dependencies"):
        feature.update(item, (dep(item, "f.test", 1.0),), feature.initialize(item))
    with pytest.raises(ValueError, match="state"):
        feature.update(item, (), None)


def test_daily_return_rejects_unrepresentable_close_and_overflow_ratio() -> None:
    feature = DailyCloseReturnFeature()
    state = feature.initialize(obs(1))
    tiny = obs(1, "1e-10000")
    result = feature.update(tiny, (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    state = feature.initialize(obs(1, "1e-300"))
    feature.update(obs(1, "1e-300"), (), state)
    result = feature.update(obs(2, "1e300"), (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE


def test_daily_return_rejects_tampered_nonpositive_decimal_close() -> None:
    feature = DailyCloseReturnFeature()
    state = feature.initialize(obs(1))
    item = obs(1)
    object.__setattr__(item.bar.close, "amount", Decimal("0"))
    result = feature.update(item, (), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None


def test_momentum_window_rejects_invalid_parameters_and_snapshot_shape() -> None:
    with pytest.raises(ValueError):
        MomentumWindowFeature(0)
    with pytest.raises(ValueError):
        MomentumWindowFeature(True)
    feature = MomentumWindowFeature(7)
    state = feature.initialize(obs(1))
    with pytest.raises(ValueError, match="period mismatch"):
        MomentumWindowFeature(14).restore_state(state.snapshot())
    broken = FeatureStateSnapshot(1, (), ())
    with pytest.raises(ValueError, match="ring buffer"):
        feature.restore_state(broken)


def test_operator_window_feature_rejects_invalid_profile_and_source_values() -> None:
    with pytest.raises(ValueError):
        RollingMarketFieldFeature(
            feature_id="f.bad",
            name="bad",
            description="bad",
            category=FeatureCategory.PRICE,
            field="close",
            window=0,
            unit="price",
            operator_kind="mean",
            formula_reference="test",
        )
    feature = RollingMarketFieldFeature(
        feature_id="volume.quote_mean.20d",
        name="quote mean",
        description="quote mean",
        category=FeatureCategory.VOLUME,
        field="quote_volume",
        window=20,
        unit="USDT",
        operator_kind="mean",
        formula_reference="test",
    )
    state = feature.initialize(obs(1))
    invalid = obs(1)
    object.__setattr__(invalid.bar, "quote_volume", Decimal("-1"))
    result = feature.update(invalid, (), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None


def test_operator_window_feature_rejects_bad_snapshot_operator() -> None:
    feature = RollingMarketFieldFeature(
        feature_id="trend.sma.close.20d",
        name="SMA20",
        description="SMA20",
        category=FeatureCategory.TREND,
        field="close",
        window=20,
        unit="price",
        operator_kind="mean",
        formula_reference="test",
        nonnegative=False,
    )
    snapshot = FeatureStateSnapshot(1, (), ())
    with pytest.raises(ValueError, match="exactly one operator"):
        feature.restore_state(snapshot)


def test_realized_volatility_rejects_invalid_window_and_input() -> None:
    with pytest.raises(ValueError):
        RealizedVolatilityFeature(1)
    feature = RealizedVolatilityFeature(20)
    state = feature.initialize(obs(1))
    invalid = obs(1)
    object.__setattr__(invalid.bar.close, "amount", Decimal("0"))
    result = feature.update(invalid, (), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None


def test_ewma_rejects_invalid_close_and_bad_snapshot() -> None:
    feature = ZeroMeanEWMAVolatilityFeature()
    state = feature.initialize(obs(1))
    invalid = obs(1)
    object.__setattr__(invalid.bar.close, "amount", Decimal("0"))
    result = feature.update(invalid, (), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    with pytest.raises(ValueError, match="variance operator"):
        feature.restore_state(FeatureStateSnapshot(1, (), ()))


def test_quote_volume_anomaly_rejects_zero_deviation_reference() -> None:
    feature = QuoteVolumeAnomalyFeature()
    state = feature.initialize(obs(1))
    for day in range(1, 31):
        result = feature.update(obs(day, quote_volume="1000"), (), state)
        state = result.state
    result = feature.update(obs(31, quote_volume="1000"), (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None


def test_drawdown_rejects_positive_drawdown() -> None:
    feature = RollingDrawdownFeature()
    item = obs(100, "120")
    high = dep(item, "price.high.rolling_max.90d", 110.0)
    with pytest.raises(ValueError, match="one rolling-high dependency"):
        feature.update(item, (), None)
    result = feature.update(item, (high,), None)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    assert result.value is None


def test_momentum_regime_requires_exact_sign() -> None:
    feature = MomentumRegimeFeature()
    item = obs(29)
    missing_sign = dep(item, "momentum.close_return.28d", 0.1)
    result = feature.update(item, (missing_sign,), None)
    assert result.validity.status is FeatureValidityStatus.DEPENDENCY_INVALID


def test_combined_market_state_rejects_unsupported_category() -> None:
    feature = CombinedMarketStateFeature()
    item = obs(300)
    trend = dep(item, "regime.trend.20_50", "SIDEWAYS")
    volatility = dep(item, "regime.volatility.rv20_vs_prior252_median", "NORMAL")
    momentum = dep(item, "regime.momentum.28", "POSITIVE")
    with pytest.raises(ValueError, match="unsupported trend"):
        feature.update(item, (trend, volatility, momentum), None)


def test_price_window_state_rejects_misaligned_history_and_snapshot() -> None:
    state = PriceWindowState(
        RingBuffer(2),
        deque(maxlen=2),
        deque(maxlen=2),
        deque(maxlen=2),
    )
    state.buffer.append(100.0, 1)
    with pytest.raises(ValueError, match="histories must be aligned"):
        PriceWindowState(
            state.buffer,
            deque(maxlen=2),
            deque(["record"], maxlen=2),
            deque(["100"], maxlen=2),
        )
    with pytest.raises(ValueError, match="one ring buffer"):
        PriceWindowState.restore(FeatureStateSnapshot(1, (), ()))


def test_operator_window_state_rejects_bad_lineage_snapshot() -> None:
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean
    from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot

    feature = RollingMarketFieldFeature(
        feature_id="trend.sma.close.20d",
        name="SMA20",
        description="SMA20",
        category=FeatureCategory.TREND,
        field="close",
        window=20,
        unit="price",
        operator_kind="mean",
        formula_reference="test",
        nonnegative=False,
    )
    state = feature.initialize(obs(1))
    snapshot = state.snapshot()
    broken = FeatureStateSnapshot(
        1,
        snapshot.operator_snapshots,
        (("window_size", 20), ("available_at_ns_json", "not-json"), ("source_record_ids_json", "[]")),
    )
    with pytest.raises(ValueError):
        OperatorWindowState.restore(broken, RollingMean)


def test_operator_window_state_rejects_operator_parameter_mismatch() -> None:
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean

    snapshot = FeatureStateSnapshot(
        1,
        (RollingMean(10).snapshot(),),
        (
            ("window_size", 20),
            ("available_at_ns_json", "[]"),
            ("source_record_ids_json", "[]"),
        ),
    )
    with pytest.raises(ValueError, match="operator window size"):
        OperatorWindowState.restore(snapshot, RollingMean)


def test_feature_computation_rejects_invalid_counts_values_and_lineage() -> None:
    from momentum_research_lab.features.base import FeatureComputation

    warming = FeatureValidity(FeatureValidityStatus.WARMING_UP, "WARMUP", "not ready")
    valid = FeatureValidity(FeatureValidityStatus.VALID)
    invalid = FeatureValidity(FeatureValidityStatus.INVALID_INPUT, "BAD", "bad input")
    with pytest.raises(ValueError, match="counts must be nonnegative"):
        FeatureComputation(None, warming, -1, 1, 0, None)
    with pytest.raises(ValueError, match="cannot exceed"):
        FeatureComputation(None, warming, 1, 1, 2, None)
    with pytest.raises(ValueError, match="returned no value"):
        FeatureComputation(None, valid, 1, 1, 1, None)
    with pytest.raises(ValueError, match="substitute value"):
        FeatureComputation(0.0, invalid, 1, 1, 0, None)
    with pytest.raises(ValueError, match="finite"):
        FeatureComputation(math.inf, valid, 1, 1, 1, None)
    with pytest.raises(ValueError, match="exact sign"):
        FeatureComputation(0.1, valid, 1, 1, 1, None, exact_sign=2)
    with pytest.raises(ValueError, match="unique and nonempty"):
        FeatureComputation(
            0.1,
            valid,
            1,
            1,
            1,
            None,
            input_record_ids=("same", "same"),
        )
    with pytest.raises(ValueError, match="unique and nonempty"):
        FeatureComputation(
            0.1,
            valid,
            1,
            1,
            1,
            None,
            dependency_result_ids=("",),
        )


def test_operator_window_feature_rejects_dependencies_state_missing_and_float_overflow() -> None:
    feature = RollingMarketFieldFeature(
        feature_id="volume.quote_mean.20d",
        name="quote mean",
        description="quote mean",
        category=FeatureCategory.VOLUME,
        field="quote_volume",
        window=20,
        unit="USDT",
        operator_kind="mean",
        formula_reference="test",
    )
    item = obs(1)
    state = feature.initialize(item)
    with pytest.raises(ValueError, match="no feature dependencies"):
        feature.update(item, (dep(item, "f.dep", 1.0),), state)
    with pytest.raises(ValueError, match="state is incompatible"):
        feature.update(item, (), None)
    missing = obs(1)
    object.__setattr__(missing.bar, "quote_volume", None)
    assert feature.update(missing, (), state).validity.status is FeatureValidityStatus.INVALID_INPUT
    huge = obs(1)
    object.__setattr__(huge.bar, "quote_volume", Decimal("1e10000"))
    assert feature.update(huge, (), state).validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE


def test_operator_window_feature_rejects_unsupported_operator_kind_and_window_restore() -> None:
    with pytest.raises(ValueError, match="unsupported rolling operator"):
        RollingMarketFieldFeature(
            feature_id="f.unsupported",
            name="unsupported",
            description="unsupported",
            category=FeatureCategory.PRICE,
            field="close",
            window=5,
            unit="price",
            operator_kind="sum",
            formula_reference="test",
        )
    feature = RollingMarketFieldFeature(
        feature_id="trend.sma.close.20d",
        name="SMA20",
        description="SMA20",
        category=FeatureCategory.TREND,
        field="close",
        window=20,
        unit="price",
        operator_kind="mean",
        formula_reference="test",
        nonnegative=False,
    )
    other = RollingMarketFieldFeature(
        feature_id="trend.sma.close.10d",
        name="SMA10",
        description="SMA10",
        category=FeatureCategory.TREND,
        field="close",
        window=10,
        unit="price",
        operator_kind="mean",
        formula_reference="test",
        nonnegative=False,
    )
    with pytest.raises(ValueError, match="window mismatch"):
        feature.restore_state(other.initialize(obs(1)).snapshot())


def test_derived_features_reject_wrong_dependency_identifiers() -> None:
    from momentum_research_lab.features.price.drawdown import RollingDrawdownFeature
    from momentum_research_lab.features.regime.combined import (
        CombinedMarketStateFeature,
        MomentumRegimeFeature,
        VolatilityRegimeFeature,
    )
    from momentum_research_lab.features.trend.moving_averages import TrendRegimeFeature, TrendSpreadFeature
    from momentum_research_lab.features.volatility.realized import AnnualizedRealizedVolatilityFeature

    item = obs(300)
    wrong = dep(item, "f.wrong", 1.0)
    with pytest.raises(ValueError, match="SMA20/SMA50"):
        TrendSpreadFeature().update(item, (wrong, wrong), None)
    with pytest.raises(ValueError, match="registered 20/50"):
        TrendRegimeFeature().update(item, (wrong,), None)
    with pytest.raises(ValueError, match="registered RV20"):
        VolatilityRegimeFeature().update(item, (wrong,), VolatilityRegimeFeature().initialize(item))
    with pytest.raises(ValueError, match="canonical 28-day"):
        MomentumRegimeFeature().update(item, (wrong,), None)
    with pytest.raises(ValueError, match="registered 90-day"):
        RollingDrawdownFeature().update(item, (wrong,), None)
    with pytest.raises(ValueError, match="dependency identifier mismatch"):
        AnnualizedRealizedVolatilityFeature(20).update(item, (wrong,), None)
    with pytest.raises(ValueError, match="dependency identifiers do not match"):
        CombinedMarketStateFeature().update(item, (wrong, wrong, wrong), None)


def test_ewma_state_rejects_decay_mean_seed_and_lineage_mismatches() -> None:
    from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance
    from momentum_research_lab.features.volatility.ewma import EWMAVolatilityState

    with pytest.raises(ValueError, match="decay"):
        EWMAVolatilityState(
            EWMAVariance(0.9, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [],
            False,
            None,
            [],
        )
    with pytest.raises(ValueError, match="zero-mean"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.RECURSIVE_MEAN),
            RingBuffer(1),
            [],
            False,
            None,
            [],
        )
    with pytest.raises(ValueError, match="one prior close"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(2),
            [],
            False,
            None,
            [],
        )
    with pytest.raises(ValueError, match="too many"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [0.0] * 31,
            False,
            None,
            [],
        )
    with pytest.raises(ValueError, match="seeded flag"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [0.0] * 30,
            False,
            None,
            [],
        )


def test_ewma_feature_rejects_dependency_and_unrepresentable_close() -> None:
    feature = ZeroMeanEWMAVolatilityFeature()
    item = obs(1)
    with pytest.raises(ValueError, match="initialized state"):
        feature.update(item, (), None)
    state = feature.initialize(item)
    tiny = obs(1, "1e-10000")
    result = feature.update(tiny, (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None


def test_ewma_restore_rejects_non_ring_close_snapshot() -> None:
    from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance
    
    feature = ZeroMeanEWMAVolatilityFeature()
    variance = EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN).snapshot()
    wrong = OperatorSnapshot.create("wrong", "1.0.0", {}, {})
    snapshot = FeatureStateSnapshot(
        1,
        (variance, wrong),
        (
            ("seed_squares_json", "[]"),
            ("seeded", False),
            ("max_available_at_ns", None),
            ("source_record_ids_json", "[]"),
        ),
    )
    with pytest.raises(ValueError, match="close buffer snapshot type"):
        feature.restore_state(snapshot)


def test_realized_volatility_state_rejects_operator_and_lineage_mismatch() -> None:
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.features.volatility.realized import RealizedVolatilityState

    with pytest.raises(ValueError, match="sample variance"):
        RealizedVolatilityState(
            20,
            RollingVariance(20, ddof=0),
            RingBuffer(2),
            deque(maxlen=21),
            deque(maxlen=21),
        )
    with pytest.raises(ValueError, match="two-close bridge"):
        RealizedVolatilityState(
            20,
            RollingVariance(20, ddof=1),
            RingBuffer(1),
            deque(maxlen=21),
            deque(maxlen=21),
        )
    with pytest.raises(ValueError, match="availability capacity"):
        RealizedVolatilityState(
            20,
            RollingVariance(20, ddof=1),
            RingBuffer(2),
            deque(maxlen=20),
            deque(maxlen=21),
        )


def test_realized_volatility_rejects_dependency_and_snapshot_mismatch() -> None:
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot

    feature = RealizedVolatilityFeature(20)
    item = obs(1)
    with pytest.raises(ValueError, match="initialized state"):
        feature.update(item, (dep(item, "f.unexpected", 0.1),), None)
    wrong_window = FeatureStateSnapshot(
        1,
        (RollingVariance(30, ddof=1).snapshot(), OperatorSnapshot.create(
            "ring_buffer",
            "1.0.0",
            {"capacity": 2},
            {"schema_version": 1, "values": [], "timestamps_ns": []},
        )),
        (("window", 30), ("available_at_ns_json", "[]"), ("source_record_ids_json", "[]")),
    )
    with pytest.raises(ValueError, match="window mismatch"):
        feature.restore_state(wrong_window)
    wrong_type = FeatureStateSnapshot(
        1,
        (RollingVariance(20, ddof=1).snapshot(), OperatorSnapshot.create("wrong", "1.0.0", {}, {})),
        (("window", 20), ("available_at_ns_json", "[]"), ("source_record_ids_json", "[]")),
    )
    with pytest.raises(ValueError, match="close-buffer snapshot"):
        feature.restore_state(wrong_type)


def test_quote_volume_anomaly_rejects_state_shape_and_restore_errors() -> None:
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.features.volume.quote_volume import VolumeAnomalyState

    with pytest.raises(ValueError, match="30-observation"):
        VolumeAnomalyState(
            RollingMean(20),
            RollingVariance(30, ddof=1),
            deque(maxlen=30),
            deque(maxlen=30),
        )
    with pytest.raises(ValueError, match="sample ddof=1"):
        VolumeAnomalyState(
            RollingMean(30),
            RollingVariance(30, ddof=0),
            deque(maxlen=30),
            deque(maxlen=30),
        )
    feature = QuoteVolumeAnomalyFeature()
    bad_snapshot = FeatureStateSnapshot(1, (), ())
    with pytest.raises(ValueError, match="mean and variance"):
        feature.restore_state(bad_snapshot)
    wrong_lineage = FeatureStateSnapshot(
        1,
        (RollingMean(30).snapshot(), RollingVariance(30, ddof=1).snapshot()),
        (("available_at_ns_json", "[]"),),
    )
    with pytest.raises(ValueError, match="missing lineage"):
        feature.restore_state(wrong_lineage)


def test_quote_log_volume_rejects_invalid_values_and_restore() -> None:
    from momentum_research_lab.features.volume.quote_volume import QuoteLogVolumeFeature

    feature = QuoteLogVolumeFeature()
    item = obs(1)
    object.__setattr__(item.bar, "quote_volume", Decimal("-1"))
    result = feature.update(item, (), None)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    huge = obs(2)
    object.__setattr__(huge.bar, "quote_volume", Decimal("1e10000"))
    result = feature.update(huge, (), None)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(ValueError, match="no restorable state"):
        feature.restore_state(FeatureStateSnapshot(1, (), ()))


def test_volatility_regime_state_rejects_median_and_lineage_shape() -> None:
    from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
    from momentum_research_lab.features.regime.combined import VolatilityRegimeState

    with pytest.raises(ValueError, match="exact 252-observation median"):
        VolatilityRegimeState(
            RollingQuantile(20, 0.5),
            deque(maxlen=252),
            deque(maxlen=252),
        )
    with pytest.raises(ValueError, match="retain 252"):
        VolatilityRegimeState(
            RollingQuantile(252, 0.5),
            deque(maxlen=20),
            deque(maxlen=20),
        )
    with pytest.raises(ValueError, match="histories must align"):
        VolatilityRegimeState(
            RollingQuantile(252, 0.5),
            deque([1], maxlen=252),
            deque([], maxlen=252),
        )


def test_volatility_regime_rejects_negative_rv_and_invalid_snapshot() -> None:
    from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile

    feature = VolatilityRegimeFeature()
    item = obs(21)
    state = feature.initialize(item)
    with pytest.raises(ValueError, match="initialized state"):
        feature.update(item, (), None)
    negative = dep(item, "volatility.realized_log_return.20d", -0.1)
    result = feature.update(item, (negative,), state)
    assert result.validity.status is FeatureValidityStatus.INVALID_INPUT
    bad_snapshot = FeatureStateSnapshot(1, (), ())
    with pytest.raises(ValueError, match="one quantile"):
        feature.restore_state(bad_snapshot)
    missing_lineage = FeatureStateSnapshot(
        1,
        (RollingQuantile(252, 0.5).snapshot(),),
        (),
    )
    with pytest.raises(KeyError):
        feature.restore_state(missing_lineage)


def test_combined_market_state_rejects_invalid_dependency_and_wrong_count() -> None:
    feature = CombinedMarketStateFeature()
    item = obs(300)
    trend = dep(item, "regime.trend.20_50", "UP")
    volatility = dep(item, "regime.volatility.rv20_vs_prior252_median", "NORMAL")
    momentum = dep(item, "regime.momentum.28", "POSITIVE")
    with pytest.raises(ValueError, match="three stateless dependencies"):
        feature.update(item, (trend, volatility), None)
    invalid_momentum = FeatureResult.create(
        feature_id=FeatureId("regime.momentum.28"),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=None,
        value_type=FeatureValueType.CATEGORICAL,
        unit="category",
        validity=FeatureValidity(FeatureValidityStatus.WARMING_UP, "WARMUP", "not ready"),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=0,
        warmup_required=29,
        warmup_observed=0,
    )
    result = feature.update(item, (trend, volatility, invalid_momentum), None)
    assert result.validity.status is FeatureValidityStatus.DEPENDENCY_INVALID


def test_stateful_feature_state_invariants_reject_incompatible_operators() -> None:
    from collections import deque

    from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.features.volatility.ewma import EWMAVolatilityState
    from momentum_research_lab.features.volatility.realized import RealizedVolatilityState
    from momentum_research_lab.features.volume.quote_volume import VolumeAnomalyState

    with pytest.raises(ValueError, match="decay"):
        EWMAVolatilityState(
            EWMAVariance(0.9, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1), [], False, None, [],
        )
    with pytest.raises(ValueError, match="zero-mean"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.RECURSIVE_MEAN),
            RingBuffer(1), [], False, None, [],
        )
    with pytest.raises(ValueError, match="one prior close"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(2), [], False, None, [],
        )
    with pytest.raises(ValueError, match="sample variance"):
        RealizedVolatilityState(
            20, RollingVariance(20, ddof=0), RingBuffer(2),
            deque(maxlen=21), deque(maxlen=21),
        )
    with pytest.raises(ValueError, match="two-close bridge"):
        RealizedVolatilityState(
            20, RollingVariance(20, ddof=1), RingBuffer(1),
            deque(maxlen=21), deque(maxlen=21),
        )
    with pytest.raises(ValueError, match="window"):
        VolumeAnomalyState(
            RollingMean(20), RollingVariance(30, ddof=1),
            deque(maxlen=30), deque(maxlen=30),
        )


def test_stateless_feature_contracts_reject_state_and_bad_dependencies() -> None:
    from momentum_research_lab.features.price.drawdown import RollingDrawdownFeature
    from momentum_research_lab.features.trend.moving_averages import TrendRegimeFeature, TrendSpreadFeature
    from momentum_research_lab.features.volume.quote_volume import QuoteLogVolumeFeature

    item = obs(100)
    wrong = dep(item, "f.wrong", 1.0)
    with pytest.raises(ValueError, match="stateless source"):
        QuoteLogVolumeFeature().update(item, (), object())
    with pytest.raises(ValueError, match="registered 90-day"):
        RollingDrawdownFeature().update(item, (wrong,), None)
    with pytest.raises(ValueError, match="SMA20/SMA50"):
        TrendSpreadFeature().update(item, (wrong, wrong), None)
    with pytest.raises(ValueError, match="registered 20/50"):
        TrendRegimeFeature().update(item, (wrong,), None)
    with pytest.raises(ValueError, match="stateless dependency"):
        TrendRegimeFeature().update(item, (), object())
    with pytest.raises(ValueError, match="no restorable state"):
        QuoteLogVolumeFeature().restore_state(FeatureStateSnapshot(1, (), ()))


def test_quote_log_volume_rejects_missing_and_float64_overflow() -> None:
    from momentum_research_lab.features.volume.quote_volume import QuoteLogVolumeFeature

    feature = QuoteLogVolumeFeature()
    item = obs(1)
    missing = replace_quote_volume(item, None)
    assert feature.update(missing, (), None).validity.status is FeatureValidityStatus.INVALID_INPUT
    huge = replace_quote_volume(item, Decimal("1e10000"))
    result = feature.update(huge, (), None)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None


def replace_quote_volume(item: FeatureObservation, value: Decimal | None) -> FeatureObservation:
    object.__setattr__(item.bar, "quote_volume", value)
    return item


def test_derived_features_propagate_invalid_dependencies_and_reject_degenerate_inputs() -> None:
    from momentum_research_lab.features.trend.moving_averages import TrendRegimeFeature, TrendSpreadFeature
    from momentum_research_lab.features.volatility.realized import AnnualizedRealizedVolatilityFeature

    item = obs(100)
    invalid = FeatureResult.create(
        feature_id=FeatureId("trend.sma.close.20d"),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=None,
        value_type=FeatureValueType.NUMERIC,
        unit="test",
        validity=FeatureValidity(FeatureValidityStatus.DEPENDENCY_INVALID, "TEST_INVALID", "test"),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=0,
        warmup_required=1,
        warmup_observed=0,
    )
    slow = dep(item, "trend.sma.close.50d", 100.0)
    result = TrendSpreadFeature().update(item, (invalid, slow), None)
    assert result.validity.status is FeatureValidityStatus.DEPENDENCY_INVALID
    zero_slow = dep(item, "trend.sma.close.50d", 0.0)
    fast = dep(item, "trend.sma.close.20d", 100.0)
    result = TrendSpreadFeature().update(item, (fast, zero_slow), None)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    bad_spread = FeatureResult.create(
        feature_id=FeatureId("trend.sma_spread.20_50"),
        feature_version="1.0.0",
        instrument_id=item.context.instrument_id,
        venue_id=item.context.venue_id,
        interval=item.context.interval,
        observation_ts_ns=item.context.observation_ts_ns,
        available_at_ns=item.context.available_at_ns,
        computed_at_ns=item.context.available_at_ns,
        value=None,
        value_type=FeatureValueType.NUMERIC,
        unit="test",
        validity=FeatureValidity(FeatureValidityStatus.DEPENDENCY_INVALID, "TEST_INVALID", "test"),
        parameter_hash="b" * 64,
        configuration_hash=item.context.configuration_hash,
        numerical_policy_version=item.context.numerical_policy_version,
        implementation_version="1.0.0",
        dataset_id=item.context.dataset_id,
        dataset_revision_id=item.context.dataset_revision_id,
        lineage_digest="c" * 64,
        input_count=0,
        warmup_required=1,
        warmup_observed=0,
    )
    assert TrendRegimeFeature().update(item, (bad_spread,), None).validity.status is FeatureValidityStatus.DEPENDENCY_INVALID
    wrong = dep(item, "f.wrong", 0.1)
    with pytest.raises(ValueError, match="dependency identifier mismatch"):
        AnnualizedRealizedVolatilityFeature(20).update(item, (wrong,), None)


def test_ewma_and_realized_features_reject_uninitialized_or_extra_dependencies() -> None:
    ewma = ZeroMeanEWMAVolatilityFeature()
    realized = RealizedVolatilityFeature(20)
    item = obs(1)
    with pytest.raises(ValueError, match="initialized state"):
        ewma.update(item, (), None)
    with pytest.raises(ValueError, match="initialized state"):
        realized.update(item, (), None)
    state = ewma.initialize(item)
    with pytest.raises(ValueError, match="initialized state"):
        ewma.update(item, (dep(item, "f.extra", 1.0),), state)
    state = realized.initialize(item)
    with pytest.raises(ValueError, match="initialized state"):
        realized.update(item, (dep(item, "f.extra", 1.0),), state)


def test_ewma_state_rejects_negative_availability_and_empty_record_id() -> None:
    from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance
    from momentum_research_lab.features.volatility.ewma import EWMAVolatilityState

    with pytest.raises(ValueError, match="availability must be nonnegative"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [],
            False,
            -1,
            [],
        )
    with pytest.raises(ValueError, match="record IDs must be nonempty"):
        EWMAVolatilityState(
            EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN),
            RingBuffer(1),
            [],
            False,
            None,
            [""],
        )


def test_ewma_restore_rejects_malformed_seed_and_wrong_ring_version() -> None:
    from momentum_research_lab.computation.operators.ewma import EWMAMeanTreatment, EWMAVariance

    feature = ZeroMeanEWMAVolatilityFeature()
    variance = EWMAVariance(0.94, EWMAMeanTreatment.ZERO_MEAN).snapshot()
    ring = OperatorSnapshot.create(
        "ring_buffer",
        "0.9",
        {"capacity": 1},
        {"schema_version": 1, "values": [], "timestamps_ns": []},
    )
    malformed_seed = FeatureStateSnapshot(
        1,
        (variance, ring),
        (
            ("seed_squares_json", "null"),
            ("seeded", False),
            ("max_available_at_ns", None),
            ("source_record_ids_json", "[]"),
        ),
    )
    with pytest.raises(ValueError, match="history must be JSON lists"):
        feature.restore_state(malformed_seed)
    valid_seed_bad_ring = FeatureStateSnapshot(
        1,
        (variance, ring),
        (
            ("seed_squares_json", "[]"),
            ("seeded", False),
            ("max_available_at_ns", None),
            ("source_record_ids_json", "[]"),
        ),
    )
    with pytest.raises(ValueError, match="close buffer snapshot type"):
        feature.restore_state(valid_seed_bad_ring)


def test_volume_anomaly_state_rejects_lineage_shape_and_invalid_snapshot_lists() -> None:
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.features.volume.quote_volume import VolumeAnomalyState

    with pytest.raises(ValueError, match="capacity"):
        VolumeAnomalyState(
            RollingMean(30),
            RollingVariance(30, ddof=1),
            deque(maxlen=20),
            deque(maxlen=30),
        )
    with pytest.raises(ValueError, match="align"):
        VolumeAnomalyState(
            RollingMean(30),
            RollingVariance(30, ddof=1),
            deque([1], maxlen=30),
            deque([], maxlen=30),
        )
    feature = QuoteVolumeAnomalyFeature()
    snapshot = FeatureStateSnapshot(
        1,
        (RollingMean(30).snapshot(), RollingVariance(30, ddof=1).snapshot()),
        (("available_at_ns_json", "null"), ("source_record_ids_json", "[]")),
    )
    with pytest.raises(ValueError, match="must be lists"):
        feature.restore_state(snapshot)


def test_quote_volume_anomaly_rejects_unrepresentable_current_volume() -> None:
    feature = QuoteVolumeAnomalyFeature()
    item = obs(1)
    state = feature.initialize(item)
    huge = obs(1)
    object.__setattr__(huge.bar, "quote_volume", Decimal("1e10000"))
    result = feature.update(huge, (), state)
    assert result.validity.status is FeatureValidityStatus.NUMERICALLY_UNSTABLE
    assert result.value is None


def test_volatility_regime_rejects_inconsistent_full_window_and_missing_snapshot_fields() -> None:
    from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
    from momentum_research_lab.features.regime.combined import VolatilityRegimeState

    feature = VolatilityRegimeFeature()
    item = obs(273)
    inconsistent = VolatilityRegimeState(
        RollingQuantile(252, 0.5),
        deque([1] * 252, maxlen=252),
        deque([f"rv-{index}" for index in range(252)], maxlen=252),
    )
    with pytest.raises(ValueError, match="median unexpectedly unavailable"):
        feature.update(
            item,
            (dep(item, "volatility.realized_log_return.20d", 0.2),),
            inconsistent,
        )
    with pytest.raises(KeyError):
        feature.restore_state(FeatureStateSnapshot(1, (RollingQuantile(252, 0.5).snapshot(),), ()))


def test_stateless_regime_features_reject_state_and_restore_calls() -> None:
    item = obs(300)
    with pytest.raises(ValueError, match="one stateless dependency"):
        MomentumRegimeFeature().update(item, (), object())
    with pytest.raises(ValueError, match="three stateless dependencies"):
        CombinedMarketStateFeature().update(item, (), object())
    with pytest.raises(ValueError, match="no restorable state"):
        MomentumRegimeFeature().restore_state(FeatureStateSnapshot(1, (), ()))
    with pytest.raises(ValueError, match="no restorable state"):
        CombinedMarketStateFeature().restore_state(FeatureStateSnapshot(1, (), ()))
