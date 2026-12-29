"""Explicit completeness coordination and proposal hand-off."""
from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import StrategyId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.strategies.portfolio.completeness import (
    CompletenessPolicy,
    InstrumentEvaluation,
    InstrumentEvaluationStatus,
)
from momentum_research_lab.strategies.portfolio.evaluator import StrategyEvaluationBatch
from momentum_research_lab.strategies.portfolio.proposals import ProposalBuildResult
from momentum_research_lab.strategies.portfolio.target_builder import build_target_proposal
from momentum_research_lab.strategies.universe import UniverseSnapshot


@dataclass(frozen=True, slots=True)
class CompletenessReport:
    policy: CompletenessPolicy
    configured_count: int
    active_count: int
    valid_count: int
    invalid_count: int
    long_count: int
    flat_count: int
    ineligible_count: int
    exclusions: tuple[InstrumentEvaluation, ...]

    def __post_init__(self) -> None:
        if min(
            self.configured_count, self.active_count, self.valid_count,
            self.invalid_count, self.long_count, self.flat_count, self.ineligible_count,
        ) < 0:
            raise ValueError("completeness counts must be nonnegative")
        if self.valid_count != self.long_count + self.flat_count:
            raise ValueError("valid count must equal LONG plus FLAT")


def completeness_report(
    evaluations: tuple[InstrumentEvaluation, ...],
) -> CompletenessReport:
    """Summarize instrument-level outcomes without converting invalid to FLAT."""
    long_count = sum(x.status is InstrumentEvaluationStatus.VALID_LONG for x in evaluations)
    flat_count = sum(x.status is InstrumentEvaluationStatus.VALID_FLAT for x in evaluations)
    invalid_count = sum(x.status is InstrumentEvaluationStatus.INVALID for x in evaluations)
    ineligible_count = sum(x.status is InstrumentEvaluationStatus.NOT_ELIGIBLE for x in evaluations)
    return CompletenessReport(
        policy=CompletenessPolicy.STAGE1_EXCLUDE_INVALID_INSTRUMENT,
        configured_count=len(evaluations),
        active_count=long_count + flat_count + invalid_count,
        valid_count=long_count + flat_count,
        invalid_count=invalid_count,
        long_count=long_count,
        flat_count=flat_count,
        ineligible_count=ineligible_count,
        exclusions=tuple(
            x
            for x in evaluations
            if x.status
            in (InstrumentEvaluationStatus.INVALID, InstrumentEvaluationStatus.NOT_ELIGIBLE)
        ),
    )


def coordinate_proposal(
    *,
    universe: UniverseSnapshot,
    batch: StrategyEvaluationBatch,
    strategy_id: StrategyId,
    strategy_version: str,
    eligible_execution_ts_ns: TimestampNs,
    configuration_hash: str,
) -> tuple[CompletenessReport, ProposalBuildResult]:
    if batch.universe_revision != universe.revision:
        raise ValueError("evaluation batch universe revision mismatch")
    if batch.decision_ts_ns != universe.decision_ts_ns.value:
        raise ValueError("evaluation batch decision timestamp mismatch")
    report = completeness_report(batch.evaluations)
    result = build_target_proposal(
        universe=universe,
        evaluations=batch.evaluations,
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        eligible_execution_ts_ns=eligible_execution_ts_ns,
        configuration_hash=configuration_hash,
    )
    return report, result
