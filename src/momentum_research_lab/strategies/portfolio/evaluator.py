"""Deterministic per-instrument strategy coordination over a PIT universe."""
from __future__ import annotations

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.portfolio.completeness import (
    InstrumentEvaluation,
    classify_evaluation,
)
from momentum_research_lab.strategies.registry import StrategyRegistry
from momentum_research_lab.strategies.validation import StrategyValidationError
from momentum_research_lab.strategies.universe import UniverseSnapshot


@dataclass(frozen=True, slots=True)
class StrategyEvaluationBatch:
    universe_revision: str
    decision_ts_ns: int
    evaluations: tuple[InstrumentEvaluation, ...]

    def __post_init__(self) -> None:
        ids = tuple(item.instrument_id for item in self.evaluations)
        if ids != tuple(sorted(ids, key=str)) or len(ids) != len(set(ids)):
            raise ValueError("evaluation batch must be uniquely ordered by InstrumentId")


def evaluate_universe(
    *,
    universe: UniverseSnapshot,
    contexts: tuple[StrategyContext, ...],
    strategy_registry: StrategyRegistry,
) -> StrategyEvaluationBatch:
    """Evaluate each active instrument independently in canonical order.

    A missing context or invalid decision is recorded against that instrument;
    it does not abort evaluation of other instruments. Unexpected programming
    errors are not swallowed.
    """
    by_id: dict[InstrumentId, StrategyContext] = {}
    for context in contexts:
        if context.instrument_id in by_id:
            raise ValueError(f"duplicate strategy context: {context.instrument_id}")
        by_id[context.instrument_id] = context
    universe_ids = {item.instrument_id for item in universe.configured_instruments}
    if not set(by_id).issubset(universe_ids):
        raise ValueError("strategy context supplied for instrument outside configured universe")

    evaluations: list[InstrumentEvaluation] = []
    for member in universe.configured_instruments:
        if member.status.value != "ACTIVE":
            evaluations.append(classify_evaluation(member.instrument_id, member.status, None))
            continue
        context = by_id.get(member.instrument_id)
        if context is None:
            from momentum_research_lab.strategies.portfolio.completeness import (
                InstrumentEvaluationStatus,
            )
            evaluations.append(
                InstrumentEvaluation(
                    member.instrument_id, member.status, InstrumentEvaluationStatus.INVALID,
                    None, "MISSING_STRATEGY_CONTEXT",
                    "eligible instrument has no PIT strategy context",
                )
            )
            continue
        if (
            context.instrument_id != member.instrument_id
            or context.venue_id != member.venue_id
            or context.quote_currency != member.quote_currency
            or context.decision_ts_ns != universe.decision_ts_ns
            or context.universe_revision != universe.revision
            or context.instrument_metadata_revision != (member.metadata_revision or "")
        ):
            from momentum_research_lab.strategies.portfolio.completeness import (
                InstrumentEvaluationStatus,
            )
            evaluations.append(
                InstrumentEvaluation(
                    member.instrument_id, member.status, InstrumentEvaluationStatus.INVALID,
                    None, "STRATEGY_CONTEXT_MISMATCH",
                    "PIT strategy context does not match the universe member or boundary",
                )
            )
            continue
        try:
            decision = strategy_registry.evaluate(context)
        except (LookupError, StrategyValidationError) as exc:
            from momentum_research_lab.strategies.portfolio.completeness import (
                InstrumentEvaluationStatus,
            )
            evaluations.append(
                InstrumentEvaluation(
                    member.instrument_id,
                    member.status,
                    InstrumentEvaluationStatus.INVALID,
                    None,
                    "STRATEGY_EVALUATION_REJECTED",
                    f"{type(exc).__name__}: {exc}",
                )
            )
            continue
        evaluations.append(classify_evaluation(member.instrument_id, member.status, decision))
    return StrategyEvaluationBatch(
        universe_revision=universe.revision,
        decision_ts_ns=universe.decision_ts_ns.value,
        evaluations=tuple(evaluations),
    )
