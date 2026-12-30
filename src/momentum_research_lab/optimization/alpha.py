"""Typed, causal alpha estimates for the Stage 7.2 optimizer boundary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.covariance import CovarianceEstimate


class AlphaValidity(StrEnum):
    """Explicit validity state for an upstream expected-return estimate."""

    VALID = "VALID"
    INVALID = "INVALID"


@dataclass(frozen=True, slots=True)
class ExpectedReturnEstimate:
    """One expected return with model, horizon, timestamp, and feature lineage."""

    instrument_id: InstrumentId
    expected_return: float | None
    horizon_periods: int
    return_convention: str
    signal_timestamp: TimestampNs
    available_at: TimestampNs
    validity: AlphaValidity
    model_id: str
    model_version: str
    alpha_snapshot_id: str
    source_feature_result_ids: tuple[str, ...]
    invalid_reason: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.horizon_periods, bool) or not isinstance(self.horizon_periods, int):
            raise TypeError("alpha horizon_periods must be an integer")
        if self.horizon_periods <= 0:
            raise ValueError("alpha horizon_periods must be a positive integer")
        if self.return_convention not in {"SIMPLE", "LOG"}:
            raise ValueError("alpha return convention must be explicitly SIMPLE or LOG")
        if self.available_at.value < self.signal_timestamp.value:
            raise ValueError("alpha availability cannot precede its signal timestamp")
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("alpha model identity must be nonempty")
        if not self.alpha_snapshot_id.strip():
            raise ValueError("alpha snapshot identity must be nonempty")
        if self.source_feature_result_ids != tuple(sorted(set(self.source_feature_result_ids))):
            raise ValueError("alpha feature lineage must be unique and canonically ordered")
        if not self.source_feature_result_ids:
            raise ValueError("alpha estimate requires feature-result lineage")
        for reference in self.source_feature_result_ids:
            if len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference):
                raise ValueError("alpha feature-result lineage must use lowercase SHA-256")
        if self.validity is AlphaValidity.VALID:
            if (
                self.expected_return is None
                or isinstance(self.expected_return, bool)
                or not isfinite(self.expected_return)
            ):
                raise ValueError("valid alpha requires a finite expected-return estimate")
            if self.invalid_reason is not None:
                raise ValueError("valid alpha cannot carry an invalidity reason")
        elif self.validity is AlphaValidity.INVALID:
            if self.expected_return is not None:
                raise ValueError("invalid alpha cannot carry a numeric expected return")
            if self.invalid_reason is None or not self.invalid_reason.strip():
                raise ValueError("invalid alpha requires a structured reason")
        else:
            raise TypeError("validity must use AlphaValidity")


def align_expected_returns(
    estimates: tuple[ExpectedReturnEstimate, ...],
    covariance: CovarianceEstimate,
    decision_timestamp: TimestampNs,
) -> tuple[float, ...]:
    """Return alpha values in covariance order after strict causal/horizon checks."""
    ids = tuple(item.instrument_id for item in estimates)
    if len(ids) != len(set(ids)):
        raise ValueError("alpha estimates must have unique instrument identifiers")
    by_id = {item.instrument_id: item for item in estimates}
    if set(by_id) != set(covariance.instrument_ids):
        raise ValueError("alpha universe must exactly match covariance instrument ordering")
    snapshot_ids = {item.alpha_snapshot_id for item in estimates}
    if len(snapshot_ids) != 1:
        raise ValueError("alpha estimates must share one immutable alpha snapshot")
    expected_horizon = (
        covariance.diagnostics.annualization_periods if covariance.annualized else 1
    )
    values: list[float] = []
    for instrument_id in covariance.instrument_ids:
        item = by_id[instrument_id]
        if item.validity is not AlphaValidity.VALID:
            raise ValueError(f"alpha estimate is invalid for instrument {instrument_id}")
        if item.signal_timestamp.value > decision_timestamp.value:
            raise ValueError("alpha signal timestamp is after the decision timestamp")
        if item.available_at.value > decision_timestamp.value:
            raise ValueError("alpha estimate was unavailable at the decision timestamp")
        if item.return_convention != covariance.return_convention:
            raise ValueError("alpha and covariance return conventions do not match")
        if item.horizon_periods != expected_horizon:
            raise ValueError("alpha and covariance estimation horizons do not match")
        assert item.expected_return is not None
        values.append(item.expected_return)
    return tuple(values)
