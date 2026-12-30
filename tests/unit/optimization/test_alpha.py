from __future__ import annotations

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.alpha import (
    AlphaValidity,
    ExpectedReturnEstimate,
    align_expected_returns,
)
from momentum_research_lab.optimization.covariance import (
    CovarianceEstimate,
    CovarianceEstimatorConfig,
    ReturnObservation,
    estimate_covariance,
)

A = InstrumentId("ASSET-A")
B = InstrumentId("ASSET-B")
DECISION = TimestampNs(10)
LINEAGE_A = "a" * 64
LINEAGE_B = "b" * 64


def covariance(*, annualize: bool = False) -> CovarianceEstimate:
    observations = tuple(
        ReturnObservation(instrument, TimestampNs(timestamp), TimestampNs(timestamp), value)
        for timestamp, a_value, b_value in (
            (2, 0.01, 0.02),
            (3, 0.02, 0.04),
            (4, 0.03, 0.06),
        )
        for instrument, value in ((A, a_value), (B, b_value))
    )
    config = CovarianceEstimatorConfig(TimestampNs(1), TimestampNs(10), DECISION, 252)
    return estimate_covariance(
        observations, (A, B), config, return_convention="SIMPLE", annualize=annualize
    )


def estimate(
    instrument_id: InstrumentId,
    value: float = 0.01,
    *,
    horizon: int = 1,
    signal: int = 8,
    available: int = 9,
    convention: str = "SIMPLE",
    validity: AlphaValidity = AlphaValidity.VALID,
) -> ExpectedReturnEstimate:
    return ExpectedReturnEstimate(
        instrument_id=instrument_id,
        expected_return=value if validity is AlphaValidity.VALID else None,
        horizon_periods=horizon,
        return_convention=convention,
        signal_timestamp=TimestampNs(signal),
        available_at=TimestampNs(available),
        validity=validity,
        model_id="ALPHA-TEST",
        model_version="1.0",
        alpha_snapshot_id="alpha-snapshot-1",
        source_feature_result_ids=(LINEAGE_A if instrument_id == A else LINEAGE_B,),
        invalid_reason="invalid source feature" if validity is AlphaValidity.INVALID else None,
    )


def test_alpha_is_aligned_to_covariance_instrument_order() -> None:
    result = align_expected_returns(
        (estimate(B, 0.02), estimate(A, 0.01)), covariance(), DECISION
    )
    assert result == (0.01, 0.02)


def test_annualized_covariance_requires_annual_expected_returns() -> None:
    with pytest.raises(ValueError, match="horizons"):
        align_expected_returns(
            (estimate(A, horizon=1), estimate(B, horizon=1)),
            covariance(annualize=True),
            DECISION,
        )


def test_alpha_and_covariance_return_conventions_must_match() -> None:
    with pytest.raises(ValueError, match="conventions"):
        align_expected_returns(
            (estimate(A, convention="LOG"), estimate(B)),
            covariance(),
            DECISION,
        )


def test_future_or_unavailable_alpha_is_rejected() -> None:
    with pytest.raises(ValueError, match="signal timestamp"):
        align_expected_returns(
            (estimate(A, signal=11), estimate(B)), covariance(), DECISION
        )
    with pytest.raises(ValueError, match="unavailable"):
        align_expected_returns(
            (estimate(A, available=11), estimate(B)), covariance(), DECISION
        )


def test_invalid_alpha_cannot_enter_optimizer_alignment() -> None:
    with pytest.raises(ValueError, match="invalid"):
        align_expected_returns(
            (estimate(A, validity=AlphaValidity.INVALID), estimate(B)),
            covariance(),
            DECISION,
        )


def test_missing_or_duplicate_alpha_is_rejected() -> None:
    with pytest.raises(ValueError, match="exactly match"):
        align_expected_returns((estimate(A),), covariance(), DECISION)
    with pytest.raises(ValueError, match="unique"):
        align_expected_returns(
            (estimate(A), estimate(A), estimate(B)), covariance(), DECISION
        )


def test_alpha_requires_canonical_feature_lineage() -> None:
    with pytest.raises(ValueError, match="canonically ordered"):
        ExpectedReturnEstimate(
            A,
            0.01,
            1,
            "SIMPLE",
            TimestampNs(8),
            TimestampNs(9),
            AlphaValidity.VALID,
            "MODEL",
            "1",
            "alpha-snapshot-1",
            ("b" * 64, "a" * 64),
        )


def test_alpha_estimates_must_share_one_snapshot() -> None:
    first = estimate(A)
    second = ExpectedReturnEstimate(
        B,
        0.02,
        1,
        "SIMPLE",
        TimestampNs(8),
        TimestampNs(9),
        AlphaValidity.VALID,
        "ALPHA-TEST",
        "1.0",
        "alpha-snapshot-2",
        (LINEAGE_B,),
    )
    with pytest.raises(ValueError, match="one immutable alpha snapshot"):
        align_expected_returns((first, second), covariance(), DECISION)
