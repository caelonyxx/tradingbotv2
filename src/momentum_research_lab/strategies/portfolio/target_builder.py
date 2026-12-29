"""Deterministic equal-weight target proposal construction."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from hashlib import sha256

from momentum_research_lab.domain.primitives import PortfolioWeight
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.strategies.portfolio.completeness import (
    InstrumentEvaluation,
    InstrumentEvaluationStatus,
)
from momentum_research_lab.strategies.portfolio.proposals import (
    InstrumentDecisionReference,
    InstrumentExclusion,
    ProposalBuildResult,
    ProposalStatus,
    TargetPortfolioProposal,
)
from momentum_research_lab.strategies.universe import UniverseSnapshot


COMPLETENESS_POLICY = "STAGE1_EXCLUDE_INVALID_INSTRUMENT"
WEIGHT_PRECISION = 28
WEIGHT_QUANTUM = Decimal("0.0000000000000000000000000001")


def build_target_proposal(
    *,
    universe: UniverseSnapshot,
    evaluations: tuple[InstrumentEvaluation, ...],
    strategy_id: object,
    strategy_version: str,
    eligible_execution_ts_ns: object,
    configuration_hash: str,
) -> ProposalBuildResult:
    """Build long-only equal weights from valid LONG instruments only.

    Invalid and ineligible instruments are explicitly zero-weighted and excluded
    from the denominator. A proposal is not emitted when no valid LONG exists.
    """
    from momentum_research_lab.domain.identifiers import StrategyId
    from momentum_research_lab.domain.primitives import TimestampNs

    if not isinstance(strategy_id, StrategyId) or not isinstance(
        eligible_execution_ts_ns, TimestampNs
    ):
        raise TypeError("strategy_id and eligible_execution_ts_ns must use domain types")
    if len(configuration_hash) != 64 or any(
        char not in "0123456789abcdef" for char in configuration_hash
    ):
        raise ValueError("configuration_hash must be lowercase SHA-256")
    if not strategy_version.strip():
        raise ValueError("strategy_version must be nonempty")
    by_id = {item.instrument_id: item for item in evaluations}
    if len(by_id) != len(evaluations):
        raise ValueError("duplicate instrument evaluation")
    universe_by_id = {item.instrument_id: item for item in universe.configured_instruments}
    if set(by_id) != set(universe_by_id):
        raise ValueError("evaluations must cover every configured universe instrument exactly once")
    if eligible_execution_ts_ns.value < universe.decision_ts_ns.value:
        raise ValueError("execution eligibility cannot precede decision boundary")

    for instrument_id, evaluation in by_id.items():
        member = universe_by_id[instrument_id]
        if evaluation.universe_status is not member.status:
            raise ValueError("evaluation universe status differs from PIT universe snapshot")
        decision = evaluation.decision
        if decision is not None:
            if (
                decision.instrument_id != instrument_id
                or decision.strategy_id != strategy_id
                or decision.strategy_version != strategy_version
                or decision.decision_ts_ns != universe.decision_ts_ns
                or decision.eligible_execution_ts_ns != eligible_execution_ts_ns
                or decision.universe_revision != universe.revision
                or decision.configuration_hash != configuration_hash
            ):
                raise ValueError("strategy decision identity does not match proposal context")
        if evaluation.status in (
            InstrumentEvaluationStatus.VALID_LONG,
            InstrumentEvaluationStatus.VALID_FLAT,
        ) and member.status.value != "ACTIVE":
            raise ValueError("ineligible universe member cannot participate in allocation")

    ordered = tuple(sorted(evaluations, key=lambda item: str(item.instrument_id)))
    active_count = sum(item.universe_status.value == "ACTIVE" for item in ordered)
    valid_long = tuple(
        item for item in ordered if item.status is InstrumentEvaluationStatus.VALID_LONG
    )
    valid_flat = tuple(
        item for item in ordered if item.status is InstrumentEvaluationStatus.VALID_FLAT
    )
    invalid = tuple(item for item in ordered if item.status is InstrumentEvaluationStatus.INVALID)
    not_eligible = tuple(
        item for item in ordered if item.status is InstrumentEvaluationStatus.NOT_ELIGIBLE
    )
    if active_count == 0:
        return ProposalBuildResult(
            ProposalStatus.NO_ELIGIBLE_INSTRUMENTS, None, "NO_ACTIVE_CONFIGURED_INSTRUMENTS"
        )
    if not valid_long:
        reason = "ALL_ACTIVE_INSTRUMENTS_INVALID" if invalid and not valid_flat else "NO_VALID_LONG_SIGNALS"
        return ProposalBuildResult(ProposalStatus.NO_VALID_LONG_SIGNALS, None, reason)

    n = len(valid_long)
    with localcontext() as ctx:
        ctx.prec = WEIGHT_PRECISION
        ctx.rounding = ROUND_HALF_EVEN
        unit = (Decimal(1) / Decimal(n)).quantize(WEIGHT_QUANTUM, rounding=ROUND_HALF_EVEN)
        weights: dict[object, Decimal] = {item.instrument_id: Decimal(0) for item in ordered}
        allocated = Decimal(0)
        for item in valid_long[:-1]:
            weights[item.instrument_id] = unit
            allocated += unit
        weights[valid_long[-1].instrument_id] = Decimal(1) - allocated
        target_weights = tuple(
            (instrument_id, PortfolioWeight(weights[instrument_id]))
            for instrument_id in sorted(weights, key=str)
        )

    exclusions: list[InstrumentExclusion] = []
    references: list[InstrumentDecisionReference] = []
    datasets: set[tuple[object, object]] = set()
    lineage: list[tuple[str, str]] = []
    for item in ordered:
        decision = item.decision
        if decision is not None:
            references.append(
                InstrumentDecisionReference(
                    item.instrument_id,
                    decision.decision_id,
                    decision.validity_status.value,
                    None if decision.signal_direction is None else decision.signal_direction.value,
                )
            )
            datasets.add((decision.dataset_id, decision.dataset_revision_id))
            lineage.append((str(item.instrument_id), decision.feature_result_id))
        if item.status in (InstrumentEvaluationStatus.INVALID, InstrumentEvaluationStatus.NOT_ELIGIBLE):
            exclusions.append(
                InstrumentExclusion(
                    item.instrument_id,
                    item.status.value,
                    item.reason_code or "UNSPECIFIED",
                    item.reason or "no reason supplied",
                    None if decision is None else decision.decision_id,
                )
            )
    lineage_digest = sha256(canonical_json_bytes(tuple(lineage))).hexdigest()
    dataset_revisions = tuple(sorted(datasets, key=lambda pair: (str(pair[0]), str(pair[1]))))
    payload = dict(
        strategy_id=strategy_id,
        strategy_version=strategy_version,
        decision_ts_ns=universe.decision_ts_ns,
        eligible_execution_ts_ns=eligible_execution_ts_ns,
        quote_currency=universe.quote_currency,
        universe_revision=universe.revision,
        completeness_policy=COMPLETENESS_POLICY,
        completeness_status="VALID_WITH_EXCLUSIONS" if exclusions else "COMPLETE",
        proposal_validity="VALID",
        target_weights=target_weights,
        active_instrument_count=active_count,
        eligible_instrument_count=active_count,
        valid_instrument_count=len(valid_long) + len(valid_flat),
        invalid_instrument_count=len(invalid),
        long_signal_count=len(valid_long),
        flat_signal_count=len(valid_flat),
        excluded_instruments=tuple(exclusions),
        instrument_decision_references=tuple(references),
        feature_lineage_digest=lineage_digest,
        dataset_revisions=dataset_revisions,
        configuration_hash=configuration_hash,
        proposal_reason="EQUAL_WEIGHT_VALID_LONG_INSTRUMENTS_ONLY",
    )
    proposal = TargetPortfolioProposal.create(**payload)
    return ProposalBuildResult(ProposalStatus.PROPOSED, proposal, "TARGET_PROPOSAL_CREATED")
