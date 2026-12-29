"""Unit tests for causal return and alpha input contracts."""

from dataclasses import replace

import pytest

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
from momentum_research_lab.optimization.alpha import (
    AlphaEstimate,
    AlphaInputError,
    AlphaInputFailureCode,
    validate_alpha_estimates,
)
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation

A = InstrumentId("BTCUSDT")
B = InstrumentId("ETHUSDT")
NOW = TimestampNs(10_000)
HASH_A = "a" * 64
HASH_B = "b" * 64
HASH_C = "c" * 64


def feature(
    instrument_id: InstrumentId,
    timestamp: int,
    value: float | None,
    *,
    convention: ReturnConvention = ReturnConvention.SIMPLE,
    valid: bool = True,
    available_at: int | None = None,
) -> FeatureResult:
    feature_id, unit = (
        ("price.simple_return.1d", "decimal_return")
        if convention is ReturnConvention.SIMPLE
        else ("price.log_return.1d", "log_return")
    )
    return FeatureResult.create(
        feature_id=FeatureId(feature_id),
        feature_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=VenueId("BINANCE"),
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(timestamp),
        available_at_ns=TimestampNs(timestamp + 1 if available_at is None else available_at),
        computed_at_ns=TimestampNs(timestamp + 2 if available_at is None else available_at + 1),
        value=value,
        value_type=FeatureValueType.NUMERIC,
        unit=unit,
        validity=(
            FeatureValidity(FeatureValidityStatus.VALID)
            if valid
            else FeatureValidity(
                FeatureValidityStatus.MISSING_OBSERVATION,
                "MISSING_BAR",
                "daily return input was unavailable",
            )
        ),
        parameter_hash=HASH_A,
        configuration_hash=HASH_B,
        numerical_policy_version="1.0.0",
        implementation_version="1.0.0",
        dataset_id=DatasetId("daily-bars"),
        dataset_revision_id=DatasetRevisionId("daily-bars-r1"),
        lineage_digest=HASH_C,
        input_count=2,
        warmup_required=1,
        warmup_observed=1,
    )


def test_return_observation_preserves_stage_five_lineage_and_quality() -> None:
    result = feature(A, 1_000, 0.025)
    observation = ReturnObservation.from_feature_result(result)
    assert observation.instrument_id == A
    assert observation.value == 0.025
    assert observation.convention is ReturnConvention.SIMPLE
    assert observation.feature_result_id == result.feature_result_id
    assert observation.lineage_digest == result.lineage_digest
    assert observation.available_at == result.available_at_ns


def test_return_observation_supports_log_returns_and_rejects_other_features() -> None:
    observation = ReturnObservation.from_feature_result(
        feature(A, 1_000, -0.015, convention=ReturnConvention.LOGARITHMIC)
    )
    assert observation.convention is ReturnConvention.LOGARITHMIC
    with pytest.raises(ValueError, match="unsupported Stage 5 return feature"):
        ReturnObservation.from_feature_result(
            FeatureResult.create(
                feature_id=FeatureId("price.close.1d"),
                feature_version="1.0.0",
                instrument_id=A,
                venue_id=VenueId("BINANCE"),
                interval=MarketDataInterval.ONE_DAY,
                observation_ts_ns=TimestampNs(1_000),
                available_at_ns=TimestampNs(1_001),
                computed_at_ns=TimestampNs(1_002),
                value=100.0,
                value_type=FeatureValueType.NUMERIC,
                unit="price",
                validity=FeatureValidity(FeatureValidityStatus.VALID),
                parameter_hash=HASH_A,
                configuration_hash=HASH_B,
                numerical_policy_version="1.0.0",
                implementation_version="1.0.0",
                dataset_id=DatasetId("daily-bars"),
                dataset_revision_id=DatasetRevisionId("daily-bars-r1"),
                lineage_digest=HASH_C,
                input_count=1,
                warmup_required=0,
                warmup_observed=0,
            )
        )


def test_invalid_return_observation_remains_missing_not_zero() -> None:
    observation = ReturnObservation.from_feature_result(
        feature(A, 1_000, None, valid=False)
    )
    assert observation.value is None
    assert observation.feature_result.validity.status is FeatureValidityStatus.MISSING_OBSERVATION


def test_alpha_estimate_requires_calibrated_forecast_and_feature_lineage() -> None:
    estimate = AlphaEstimate.create(
        instrument_id=A,
        expected_return_per_period=0.001,
        signal_timestamp=TimestampNs(1_000),
        available_at=TimestampNs(1_001),
        computed_at=TimestampNs(1_002),
        forecast_horizon_periods=28,
        frequency=MarketDataInterval.ONE_DAY,
        return_convention=ReturnConvention.SIMPLE,
        model_id="CALIBRATED_ALPHA",
        model_version="1.0.0",
        configuration_hash=HASH_A,
        feature_result_refs=(HASH_B,),
        validity=FeatureValidity(FeatureValidityStatus.VALID),
    )
    assert estimate.expected_return_per_period == 0.001
    assert estimate.alpha_estimate_id == replace(estimate).alpha_estimate_id
    with pytest.raises(ValueError, match="feature lineage"):
        AlphaEstimate.create(
            instrument_id=A,
            expected_return_per_period=0.001,
            signal_timestamp=TimestampNs(1_000),
            available_at=TimestampNs(1_001),
            computed_at=TimestampNs(1_002),
            forecast_horizon_periods=28,
            frequency=MarketDataInterval.ONE_DAY,
            return_convention=ReturnConvention.SIMPLE,
            model_id="CALIBRATED_ALPHA",
            model_version="1.0.0",
            configuration_hash=HASH_A,
            feature_result_refs=(),
            validity=FeatureValidity(FeatureValidityStatus.VALID),
        )


def test_invalid_alpha_estimate_cannot_substitute_zero() -> None:
    with pytest.raises(ValueError, match="cannot carry a substitute expected return"):
        AlphaEstimate.create(
            instrument_id=A,
            expected_return_per_period=0.0,
            signal_timestamp=TimestampNs(1_000),
            available_at=TimestampNs(1_001),
            computed_at=TimestampNs(1_002),
            forecast_horizon_periods=28,
            frequency=MarketDataInterval.ONE_DAY,
            return_convention=ReturnConvention.SIMPLE,
            model_id="CALIBRATED_ALPHA",
            model_version="1.0.0",
            configuration_hash=HASH_A,
            feature_result_refs=(HASH_B,),
            validity=FeatureValidity(
                FeatureValidityStatus.MISSING_OBSERVATION,
                "NO_FORECAST",
                "forecast was not produced",
            ),
        )


def test_alpha_estimate_identity_is_content_addressed() -> None:
    estimate = AlphaEstimate.create(
        instrument_id=A,
        expected_return_per_period=0.001,
        signal_timestamp=TimestampNs(1_000),
        available_at=TimestampNs(1_001),
        computed_at=TimestampNs(1_002),
        forecast_horizon_periods=28,
        frequency=MarketDataInterval.ONE_DAY,
        return_convention=ReturnConvention.SIMPLE,
        model_id="CALIBRATED_ALPHA",
        model_version="1.0.0",
        configuration_hash=HASH_A,
        feature_result_refs=(HASH_B,),
        validity=FeatureValidity(FeatureValidityStatus.VALID),
    )
    with pytest.raises(ValueError, match="does not match"):
        replace(estimate, alpha_estimate_id="f" * 64)



def alpha_estimate(
    instrument_id: InstrumentId,
    *,
    expected_return: float | None = 0.001,
    signal_timestamp: int = 1_000,
    convention: ReturnConvention = ReturnConvention.SIMPLE,
    valid: bool = True,
    model_id: str = "CALIBRATED_ALPHA",
) -> AlphaEstimate:
    return AlphaEstimate.create(
        instrument_id=instrument_id,
        expected_return_per_period=expected_return,
        signal_timestamp=TimestampNs(signal_timestamp),
        available_at=TimestampNs(signal_timestamp + 1),
        computed_at=TimestampNs(signal_timestamp + 2),
        forecast_horizon_periods=28,
        frequency=MarketDataInterval.ONE_DAY,
        return_convention=convention,
        model_id=model_id,
        model_version="1.0.0",
        configuration_hash=HASH_A,
        feature_result_refs=(HASH_B if instrument_id == A else HASH_C,),
        validity=(
            FeatureValidity(FeatureValidityStatus.VALID)
            if valid
            else FeatureValidity(
                FeatureValidityStatus.MISSING_OBSERVATION,
                "NO_FORECAST",
                "forecast was unavailable",
            )
        ),
    )


def test_alpha_input_validation_requires_one_causal_forecast_per_eligible_asset() -> None:
    estimates = validate_alpha_estimates(
        (B, A),
        (alpha_estimate(B, expected_return=0.002), alpha_estimate(A)),
        decision_timestamp=TimestampNs(2_000),
        return_convention=ReturnConvention.SIMPLE,
        frequency=MarketDataInterval.ONE_DAY,
    )
    assert tuple(item.instrument_id for item in estimates) == (A, B)


def test_missing_invalid_and_future_alpha_forecasts_fail_closed() -> None:
    with pytest.raises(AlphaInputError) as missing:
        validate_alpha_estimates(
            (A, B),
            (alpha_estimate(A),),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert missing.value.code is AlphaInputFailureCode.MISSING_FORECAST

    with pytest.raises(AlphaInputError) as invalid:
        validate_alpha_estimates(
            (A,),
            (alpha_estimate(A, expected_return=None, valid=False),),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert invalid.value.code is AlphaInputFailureCode.INVALID_FORECAST

    with pytest.raises(AlphaInputError) as future:
        validate_alpha_estimates(
            (A,),
            (alpha_estimate(A, signal_timestamp=2_001),),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert future.value.code is AlphaInputFailureCode.FUTURE_FORECAST


def test_incompatible_alpha_conventions_or_models_are_rejected() -> None:
    with pytest.raises(AlphaInputError) as convention:
        validate_alpha_estimates(
            (A,),
            (alpha_estimate(A, convention=ReturnConvention.LOGARITHMIC),),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert convention.value.code is AlphaInputFailureCode.INCOMPATIBLE_FORECAST

    with pytest.raises(AlphaInputError) as model:
        validate_alpha_estimates(
            (A, B),
            (alpha_estimate(A), alpha_estimate(B, model_id="OTHER_MODEL")),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert model.value.code is AlphaInputFailureCode.INCOMPATIBLE_FORECAST


def test_no_alpha_forecasts_are_accepted_when_no_eligible_instruments_remain() -> None:
    assert (
        validate_alpha_estimates(
            (),
            (),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
        == ()
    )
    with pytest.raises(AlphaInputError) as error:
        validate_alpha_estimates(
            (),
            (alpha_estimate(A),),
            decision_timestamp=TimestampNs(2_000),
            return_convention=ReturnConvention.SIMPLE,
            frequency=MarketDataInterval.ONE_DAY,
        )
    assert error.value.code is AlphaInputFailureCode.UNEXPECTED_INSTRUMENT
