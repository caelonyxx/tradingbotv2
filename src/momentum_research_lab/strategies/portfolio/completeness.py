"""Explicit Stage 1-compatible per-instrument completeness policy."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.universe import UniverseStatus


class CompletenessPolicy(StrEnum):
    STAGE1_EXCLUDE_INVALID_INSTRUMENT = "STAGE1_EXCLUDE_INVALID_INSTRUMENT"


class InstrumentEvaluationStatus(StrEnum):
    VALID_LONG = "VALID_LONG"
    VALID_FLAT = "VALID_FLAT"
    INVALID = "INVALID"
    NOT_ELIGIBLE = "NOT_ELIGIBLE"


@dataclass(frozen=True, slots=True)
class InstrumentEvaluation:
    instrument_id: InstrumentId
    universe_status: UniverseStatus
    status: InstrumentEvaluationStatus
    decision: StrategyDecision | None
    reason_code: str | None
    reason: str | None

    def __post_init__(self) -> None:
        if self.decision is not None and self.decision.instrument_id != self.instrument_id:
            raise ValueError("evaluation decision instrument identity mismatch")
        if self.status is InstrumentEvaluationStatus.INVALID:
            if self.universe_status is not UniverseStatus.ACTIVE:
                raise ValueError("only ACTIVE instruments can have invalid strategy evaluations")
            if self.decision is not None and self.decision.is_valid:
                raise ValueError("invalid evaluation cannot contain a valid decision")
            if not self.reason_code or not self.reason:
                raise ValueError("invalid evaluation requires a structured failure reason")
        elif self.status is InstrumentEvaluationStatus.NOT_ELIGIBLE:
            if self.universe_status is UniverseStatus.ACTIVE:
                raise ValueError("ACTIVE instrument cannot be classified as not eligible")
            if self.decision is not None:
                raise ValueError("ineligible instrument cannot have a strategy decision")
            if not self.reason_code or not self.reason:
                raise ValueError("ineligible instrument requires a reason")
        else:
            if self.universe_status is not UniverseStatus.ACTIVE:
                raise ValueError("valid strategy signal requires ACTIVE PIT universe membership")
            if self.decision is None or not self.decision.is_valid:
                raise ValueError("valid evaluation requires a valid strategy decision")
            expected = (
                SignalDirection.LONG
                if self.status is InstrumentEvaluationStatus.VALID_LONG
                else SignalDirection.FLAT
            )
            if self.decision.signal_direction is not expected:
                raise ValueError("evaluation direction disagrees with strategy decision")


def classify_evaluation(
    instrument_id: InstrumentId,
    universe_status: UniverseStatus,
    decision: StrategyDecision | None,
) -> InstrumentEvaluation:
    """Convert one instrument outcome to an explicit validity state; never impute."""
    if universe_status is not UniverseStatus.ACTIVE:
        return InstrumentEvaluation(
            instrument_id, universe_status, InstrumentEvaluationStatus.NOT_ELIGIBLE,
            None, universe_status.value, f"instrument is not eligible: {universe_status.value}",
        )
    if decision is None:
        return InstrumentEvaluation(
            instrument_id, universe_status, InstrumentEvaluationStatus.INVALID,
            None, "MISSING_STRATEGY_DECISION", "eligible instrument has no strategy decision",
        )
    if decision.instrument_id != instrument_id:
        raise ValueError("strategy decision instrument does not match universe member")
    if not decision.is_valid:
        return InstrumentEvaluation(
            instrument_id, universe_status, InstrumentEvaluationStatus.INVALID,
            decision, decision.validity_reason_code or "INVALID_DECISION",
            decision.validity_reason or decision.decision_reason,
        )
    if decision.signal_direction is SignalDirection.LONG:
        status = InstrumentEvaluationStatus.VALID_LONG
    elif decision.signal_direction is SignalDirection.FLAT:
        status = InstrumentEvaluationStatus.VALID_FLAT
    else:
        return InstrumentEvaluation(
            instrument_id, universe_status, InstrumentEvaluationStatus.INVALID,
            None, "UNSUPPORTED_SIGNAL_DIRECTION", "baseline supports LONG and FLAT only",
        )
    return InstrumentEvaluation(instrument_id, universe_status, status, decision, None, None)
