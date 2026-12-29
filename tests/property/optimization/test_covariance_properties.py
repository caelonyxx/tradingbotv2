"""Property tests for covariance symmetry, PSD and deterministic ordering."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    VenueId,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.optimization.covariance import (
    CovarianceConfig,
    SampleCovarianceEstimator,
)
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
C = InstrumentId("SOLUSDT")
DAY_NS = 86_400_000_000_000
BASE = 1_000_000_000_000


def observation(instrument_id: InstrumentId, index: int, value: float) -> ReturnObservation:
    timestamp = BASE + index * DAY_NS
    result = FeatureResult.create(
        feature_id=FeatureId("price.simple_return.1d"),
        feature_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VenueId("BINANCE"),
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(timestamp),
        available_at_ns=TimestampNs(timestamp + 1),
        computed_at_ns=TimestampNs(timestamp + 2),
        value=value,
        value_type=FeatureValueType.NUMERIC,
        unit="decimal_return",
        validity=FeatureValidity(FeatureValidityStatus.VALID),
        parameter_hash="a" * 64,
        configuration_hash="b" * 64,
        numerical_policy_version="1.0.0",
        implementation_version="1.0.0",
        dataset_id=DatasetId("daily-bars"),
        dataset_revision_id=DatasetRevisionId("daily-bars-r1"),
        lineage_digest="c" * 64,
        input_count=2,
        warmup_required=1,
        warmup_observed=1,
    )
    return ReturnObservation.from_feature_result(result)


@settings(max_examples=50, deadline=None)
@given(
    values=st.lists(
        st.tuples(
            st.floats(min_value=-0.5, max_value=0.5, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-0.5, max_value=0.5, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-0.5, max_value=0.5, allow_nan=False, allow_infinity=False),
        ),
        min_size=2,
        max_size=20,
    )
)
def test_complete_case_sample_covariance_is_symmetric_psd(
    values: list[tuple[float, float, float]],
) -> None:
    instruments = (A, B, C)
    observations = tuple(
        observation(instrument_id, index, row[column])
        for index, row in enumerate(values)
        for column, instrument_id in enumerate(instruments)
    )
    estimator = SampleCovarianceEstimator(
        CovarianceConfig(
            len(values),
            len(values),
            ReturnConvention.SIMPLE,
        )
    )
    estimate = estimator.estimate(
        instruments,
        observations,
        decision_timestamp=TimestampNs(BASE + len(values) * DAY_NS),
    )
    matrix = estimate.covariance_matrix
    assert all(
        matrix[row][column] == matrix[column][row]
        for row in range(3)
        for column in range(3)
    )
    assert estimate.diagnostics.positive_semidefinite
    assert all(value >= 0 for value in estimate.variances)


@settings(max_examples=40, deadline=None)
@given(
    values=st.lists(
        st.tuples(
            st.floats(min_value=-0.2, max_value=0.2, allow_nan=False, allow_infinity=False),
            st.floats(min_value=-0.2, max_value=0.2, allow_nan=False, allow_infinity=False),
        ),
        min_size=2,
        max_size=15,
    )
)
def test_covariance_is_invariant_to_input_record_order(
    values: list[tuple[float, float]],
) -> None:
    instruments = (A, B)
    observations = tuple(
        observation(instrument_id, index, row[column])
        for index, row in enumerate(values)
        for column, instrument_id in enumerate(instruments)
    )
    estimator = SampleCovarianceEstimator(
        CovarianceConfig(len(values), len(values), ReturnConvention.SIMPLE)
    )
    decision = TimestampNs(BASE + len(values) * DAY_NS)
    first = estimator.estimate(instruments, observations, decision_timestamp=decision)
    second = estimator.estimate(
        instruments, tuple(reversed(observations)), decision_timestamp=decision
    )
    assert first.covariance_matrix == second.covariance_matrix
    assert first.feature_result_ids == second.feature_result_ids
