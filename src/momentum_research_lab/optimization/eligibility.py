"""Adapters from accepted Stage 5 decisions to Stage 7 eligibility states."""

from __future__ import annotations

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.constraints import InstrumentEligibility
from momentum_research_lab.strategies.multi_instrument import InstrumentExclusion
from momentum_research_lab.strategies.results import StrategyDecision


def build_instrument_eligibility(
    configured_instrument_ids: tuple[InstrumentId, ...],
    decisions: tuple[StrategyDecision, ...],
    exclusions: tuple[InstrumentExclusion, ...] = (),
    *,
    decision_timestamp: TimestampNs,
) -> tuple[InstrumentEligibility, ...]:
    """Preserve Stage 5 decision validity and exclusion reasons without inventing signals."""
    if len(configured_instrument_ids) != len(set(configured_instrument_ids)):
        raise ValueError("configured instrument IDs must be unique")
    if any(item.decision_ts_ns.value > decision_timestamp.value for item in decisions):
        raise ValueError("future Stage 5 decision cannot enter portfolio eligibility")
    decision_ids = tuple(item.instrument_id for item in decisions)
    exclusion_ids = tuple(item.instrument_id for item in exclusions)
    if len(decision_ids) != len(set(decision_ids)):
        raise ValueError("strategy decisions must have unique instrument IDs")
    if len(exclusion_ids) != len(set(exclusion_ids)):
        raise ValueError("instrument exclusions must have unique instrument IDs")
    configured = set(configured_instrument_ids)
    if not set(decision_ids).issubset(configured) or not set(exclusion_ids).issubset(
        configured
    ):
        raise ValueError(
            "decision and exclusion instruments must belong to the configured universe"
        )
    if set(decision_ids) & set(exclusion_ids):
        raise ValueError("an instrument cannot have both a strategy decision and an exclusion")
    decisions_by_id = {item.instrument_id: item for item in decisions}
    exclusions_by_id = {item.instrument_id: item for item in exclusions}
    result: list[InstrumentEligibility] = []
    for instrument_id in sorted(configured_instrument_ids, key=str):
        decision = decisions_by_id.get(instrument_id)
        if decision is not None:
            if decision.is_valid:
                direction = decision.signal_direction
                if direction not in (SignalDirection.LONG, SignalDirection.FLAT):
                    raise ValueError("valid Stage 5 decision has no supported signal direction")
                result.append(
                    InstrumentEligibility(
                        instrument_id,
                        True,
                        direction,
                        source_decision_id=decision.decision_id,
                        source_feature_result_id=decision.feature_result_id,
                    )
                )
            else:
                result.append(
                    InstrumentEligibility(
                        instrument_id,
                        False,
                        None,
                        decision.validity_reason_code or "INVALID_DECISION",
                        decision.validity_reason or "Stage 5 decision is invalid",
                        source_decision_id=decision.decision_id,
                        source_feature_result_id=decision.feature_result_id,
                    )
                )
            continue
        exclusion = exclusions_by_id.get(instrument_id)
        if exclusion is not None:
            result.append(
                InstrumentEligibility(
                    instrument_id,
                    False,
                    None,
                    exclusion.reason_code,
                    exclusion.reason,
                    source_exclusion_refs=exclusion.feature_result_refs,
                )
            )
        else:
            result.append(
                InstrumentEligibility(
                    instrument_id,
                    False,
                    None,
                    "MISSING_DECISION",
                    "No Stage 5 strategy decision or explicit exclusion was supplied",
                )
            )
    return tuple(result)
