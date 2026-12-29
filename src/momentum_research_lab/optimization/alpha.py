"""Explicit, causally available expected-return forecasts for portfolio optimization."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.validity import FeatureValidity
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.returns import ReturnConvention


@dataclass(frozen=True, slots=True)
class AlphaEstimate:
    """A calibrated per-period expected return, never a raw trailing momentum value."""

    alpha_estimate_id: str
    instrument_id: InstrumentId
    expected_return_per_period: float | None
    signal_timestamp: TimestampNs
    available_at: TimestampNs
    computed_at: TimestampNs
    forecast_horizon_periods: int
    frequency: MarketDataInterval
    return_convention: ReturnConvention
    model_id: str
    model_version: str
    configuration_hash: str
    feature_result_refs: tuple[str, ...]
    validity: FeatureValidity

    def __post_init__(self) -> None:
        for name in ("alpha_estimate_id", "configuration_hash"):
            digest = getattr(self, name)
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError(f"{name} must be lowercase SHA-256")
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("alpha model identity must be nonempty")
        if self.forecast_horizon_periods <= 0:
            raise ValueError("forecast horizon must be a positive number of periods")
        if self.available_at.value < self.signal_timestamp.value:
            raise ValueError("alpha availability cannot precede its signal timestamp")
        if self.computed_at.value < self.available_at.value:
            raise ValueError("alpha cannot be computed before it is available")
        if self.feature_result_refs != tuple(sorted(set(self.feature_result_refs))):
            raise ValueError("alpha feature references must be unique and canonically ordered")
        if any(
            len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference)
            for reference in self.feature_result_refs
        ):
            raise ValueError("alpha feature references must be lowercase SHA-256")
        if self.validity.is_valid:
            if (
                self.expected_return_per_period is None
                or isinstance(self.expected_return_per_period, bool)
                or not math.isfinite(self.expected_return_per_period)
            ):
                raise ValueError("valid alpha estimate requires a finite expected return")
            if not self.feature_result_refs:
                raise ValueError("valid alpha estimate requires feature lineage")
        elif self.expected_return_per_period is not None:
            raise ValueError("invalid alpha estimate cannot carry a substitute expected return")
        expected_id = sha256(
            canonical_json_bytes(
                {
                    "instrument_id": self.instrument_id,
                    "expected_return_per_period": self.expected_return_per_period,
                    "signal_timestamp": self.signal_timestamp,
                    "available_at": self.available_at,
                    "computed_at": self.computed_at,
                    "forecast_horizon_periods": self.forecast_horizon_periods,
                    "frequency": self.frequency,
                    "return_convention": self.return_convention,
                    "model_id": self.model_id,
                    "model_version": self.model_version,
                    "configuration_hash": self.configuration_hash,
                    "feature_result_refs": self.feature_result_refs,
                    "validity": self.validity,
                }
            )
        ).hexdigest()
        if self.alpha_estimate_id != expected_id:
            raise ValueError("alpha_estimate_id does not match its immutable content")

    @classmethod
    def create(
        cls,
        *,
        instrument_id: InstrumentId,
        expected_return_per_period: float | None,
        signal_timestamp: TimestampNs,
        available_at: TimestampNs,
        computed_at: TimestampNs,
        forecast_horizon_periods: int,
        frequency: MarketDataInterval,
        return_convention: ReturnConvention,
        model_id: str,
        model_version: str,
        configuration_hash: str,
        feature_result_refs: tuple[str, ...],
        validity: FeatureValidity,
    ) -> AlphaEstimate:
        refs = tuple(sorted(set(feature_result_refs)))
        payload = {
            "instrument_id": instrument_id,
            "expected_return_per_period": expected_return_per_period,
            "signal_timestamp": signal_timestamp,
            "available_at": available_at,
            "computed_at": computed_at,
            "forecast_horizon_periods": forecast_horizon_periods,
            "frequency": frequency,
            "return_convention": return_convention,
            "model_id": model_id,
            "model_version": model_version,
            "configuration_hash": configuration_hash,
            "feature_result_refs": refs,
            "validity": validity,
        }
        estimate_id = sha256(canonical_json_bytes(payload)).hexdigest()
        return cls(
            estimate_id,
            instrument_id,
            expected_return_per_period,
            signal_timestamp,
            available_at,
            computed_at,
            forecast_horizon_periods,
            frequency,
            return_convention,
            model_id,
            model_version,
            configuration_hash,
            refs,
            validity,
        )



class AlphaInputFailureCode(StrEnum):
    MISSING_FORECAST = "MISSING_FORECAST"
    INVALID_FORECAST = "INVALID_FORECAST"
    DUPLICATE_FORECAST = "DUPLICATE_FORECAST"
    UNEXPECTED_INSTRUMENT = "UNEXPECTED_INSTRUMENT"
    FUTURE_FORECAST = "FUTURE_FORECAST"
    INCOMPATIBLE_FORECAST = "INCOMPATIBLE_FORECAST"


class AlphaInputError(ValueError):
    """Structured alpha input validation failure."""

    def __init__(self, code: AlphaInputFailureCode, diagnostic: str) -> None:
        super().__init__(diagnostic)
        self.code = code
        self.diagnostic = diagnostic


def validate_alpha_estimates(
    instrument_ids: tuple[InstrumentId, ...],
    estimates: tuple[AlphaEstimate, ...],
    *,
    decision_timestamp: TimestampNs,
    return_convention: ReturnConvention,
    frequency: MarketDataInterval,
) -> tuple[AlphaEstimate, ...]:
    """Require one causal, valid, unit-compatible forecast for each eligible instrument."""
    if len(instrument_ids) != len(set(instrument_ids)):
        raise AlphaInputError(
            AlphaInputFailureCode.DUPLICATE_FORECAST,
            "eligible alpha instrument universe contains duplicates",
        )
    if not instrument_ids:
        if estimates:
            raise AlphaInputError(
                AlphaInputFailureCode.UNEXPECTED_INSTRUMENT,
                "alpha forecasts cannot be supplied when no eligible instruments remain",
            )
        return ()
    ordered_ids = tuple(sorted(instrument_ids, key=str))
    expected = set(ordered_ids)
    estimate_ids = tuple(item.instrument_id for item in estimates)
    if len(estimate_ids) != len(set(estimate_ids)):
        raise AlphaInputError(
            AlphaInputFailureCode.DUPLICATE_FORECAST,
            "multiple alpha forecasts exist for one instrument",
        )
    if any(instrument_id not in expected for instrument_id in estimate_ids):
        raise AlphaInputError(
            AlphaInputFailureCode.UNEXPECTED_INSTRUMENT,
            "alpha forecast contains an instrument outside the eligible universe",
        )
    by_instrument = {item.instrument_id: item for item in estimates}
    missing = tuple(
        instrument_id for instrument_id in ordered_ids if instrument_id not in by_instrument
    )
    if missing:
        raise AlphaInputError(
            AlphaInputFailureCode.MISSING_FORECAST,
            f"expected-return forecast is missing for instruments: {missing}",
        )
    ordered = tuple(by_instrument[instrument_id] for instrument_id in ordered_ids)
    if any(not item.validity.is_valid for item in ordered):
        raise AlphaInputError(
            AlphaInputFailureCode.INVALID_FORECAST,
            "invalid alpha forecast cannot be substituted with zero",
        )
    if any(
        item.signal_timestamp.value > decision_timestamp.value
        or item.available_at.value > decision_timestamp.value
        or item.computed_at.value > decision_timestamp.value
        for item in ordered
    ):
        raise AlphaInputError(
            AlphaInputFailureCode.FUTURE_FORECAST,
            "alpha forecast is not available by the portfolio decision timestamp",
        )
    if any(
        item.return_convention is not return_convention or item.frequency is not frequency
        for item in ordered
    ):
        raise AlphaInputError(
            AlphaInputFailureCode.INCOMPATIBLE_FORECAST,
            "alpha forecast return convention/frequency differs from covariance inputs",
        )
    horizons = {item.forecast_horizon_periods for item in ordered}
    model_identities = {
        (item.model_id, item.model_version, item.configuration_hash) for item in ordered
    }
    if len(horizons) != 1 or len(model_identities) != 1:
        raise AlphaInputError(
            AlphaInputFailureCode.INCOMPATIBLE_FORECAST,
            "alpha forecasts must share one horizon and calibrated model configuration",
        )
    return ordered
