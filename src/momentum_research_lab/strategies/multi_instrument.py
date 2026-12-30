"""Deterministic multi-instrument universe evaluation and target proposals.

Instrument-level invalidity is isolated from portfolio-level validity. Historical
universe uncertainty is governed separately by the explicit completeness policy.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Protocol

from momentum_research_lab.domain.enums import InstrumentStatus, SignalDirection
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity, InstrumentMetadataRecord
from momentum_research_lab.domain.primitives import Currency, PortfolioWeight, TimestampNs
from momentum_research_lab.engine.scheduler.barrier import BarrierStatus, SimulationBarrier
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.momentum_28d.timing import next_daily_open_at_or_after
from momentum_research_lab.strategies.registry import StrategyRegistry
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.validation import StrategyValidationError

_WEIGHT_QUANTUM = Decimal("0.000000000001")


class UniverseEligibility(StrEnum):
    ELIGIBLE = "ELIGIBLE"
    NOT_YET_LISTED = "NOT_YET_LISTED"
    DELISTED = "DELISTED"
    SUSPENDED = "SUSPENDED"
    INACTIVE = "INACTIVE"
    UNKNOWN_STATUS = "UNKNOWN_STATUS"
    QUOTE_INCOMPATIBLE = "QUOTE_INCOMPATIBLE"


class CompletenessPolicy(StrEnum):
    STRICT_ALL_ELIGIBLE = "STRICT_ALL_ELIGIBLE"
    VALID_SUBSET = "VALID_SUBSET"


class InstrumentMetadataLookup(Protocol):
    """Stage 3 point-in-time metadata lookup interface."""

    def lookup(
        self,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentMetadataRecord | None: ...


@dataclass(frozen=True, slots=True)
class UniverseInstrument:
    """One configured universe member and its point-in-time metadata evidence."""

    identity: InstrumentIdentity
    metadata: InstrumentMetadataRecord | None

    def __post_init__(self) -> None:
        if self.identity.venue_id != VenueId("binance_spot"):
            raise ValueError("initial Stage 5.4 universe supports Binance Spot only")
        if self.metadata is not None and self.metadata.instrument_id != self.identity.instrument_id:
            raise ValueError("universe identity and metadata instrument IDs differ")


def resolve_universe(
    identities: tuple[InstrumentIdentity, ...],
    registry: InstrumentMetadataLookup,
    *,
    decision_ts_ns: TimestampNs,
    snapshot_cutoff_ns: TimestampNs,
) -> tuple[UniverseInstrument, ...]:
    """Resolve configured identities through the canonical Stage 3 PIT registry."""
    ordered = tuple(sorted(identities, key=lambda item: str(item.instrument_id)))
    ids = tuple(item.instrument_id for item in ordered)
    if len(ids) != len(set(ids)):
        raise ValueError("configured universe contains duplicate instrument IDs")
    return tuple(
        UniverseInstrument(
            identity,
            registry.lookup(
                identity.instrument_id,
                valid_at_ns=decision_ts_ns,
                decision_ts_ns=decision_ts_ns,
                snapshot_cutoff_ns=snapshot_cutoff_ns,
            ),
        )
        for identity in ordered
    )


@dataclass(frozen=True, slots=True)
class InstrumentExclusion:
    instrument_id: InstrumentId
    reason_code: str
    reason: str
    feature_result_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.reason_code.strip() or not self.reason.strip():
            raise ValueError("instrument exclusion requires a reason code and description")
        if self.feature_result_refs != tuple(sorted(set(self.feature_result_refs))):
            raise ValueError("excluded feature references must be unique and canonically ordered")
        for reference in self.feature_result_refs:
            if len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference):
                raise ValueError("excluded feature references must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class MultiInstrumentEvaluation:
    """Decisions and structured instrument-local failures from one evaluation batch."""

    decisions: tuple[StrategyDecision, ...]
    failures: tuple[InstrumentExclusion, ...]

    def __post_init__(self) -> None:
        decision_ids = tuple(item.instrument_id for item in self.decisions)
        failure_ids = tuple(item.instrument_id for item in self.failures)
        if decision_ids != tuple(sorted(decision_ids, key=str)):
            raise ValueError("multi-instrument decisions must be canonically ordered")
        if failure_ids != tuple(sorted(failure_ids, key=str)):
            raise ValueError("multi-instrument failures must be canonically ordered")
        if len(decision_ids) != len(set(decision_ids)):
            raise ValueError("multi-instrument decisions must be unique")
        if len(failure_ids) != len(set(failure_ids)):
            raise ValueError("multi-instrument failures must be unique")
        if set(decision_ids).intersection(failure_ids):
            raise ValueError("an instrument cannot have both a decision and an evaluation failure")


@dataclass(frozen=True, slots=True)
class AllocationAudit:
    configured_count: int
    eligible_count: int
    valid_count: int
    invalid_count: int
    long_count: int
    flat_count: int
    excluded_count: int

    def __post_init__(self) -> None:
        values = (
            self.configured_count,
            self.eligible_count,
            self.valid_count,
            self.invalid_count,
            self.long_count,
            self.flat_count,
            self.excluded_count,
        )
        if any(value < 0 for value in values):
            raise ValueError("allocation counts must be nonnegative")
        if self.valid_count + self.invalid_count > self.eligible_count:
            raise ValueError("valid and invalid counts cannot exceed eligible count")
        if self.excluded_count != self.configured_count - self.valid_count:
            raise ValueError("excluded count must reconcile with configured and valid counts")
        if self.long_count + self.flat_count != self.valid_count:
            raise ValueError("valid decisions must partition into LONG and FLAT")


@dataclass(frozen=True, slots=True)
class TargetPortfolioProposal:
    """Immutable target proposal; it is not a portfolio/accounting state."""

    proposal_id: str
    strategy_id: StrategyId
    strategy_version: str
    decision_ts_ns: TimestampNs
    snapshot_cutoff_ns: TimestampNs
    eligible_execution_ts_ns: TimestampNs
    quote_currency: Currency
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    dataset_revisions: tuple[tuple[DatasetId, DatasetRevisionId], ...]
    configuration_hash: str
    universe_revision: str
    completeness_policy: CompletenessPolicy
    completeness_status: str
    proposal_validity: str
    weights: tuple[tuple[InstrumentId, PortfolioWeight], ...]
    decision_refs: tuple[tuple[InstrumentId, str, str], ...]
    feature_lineage_digest: str
    audit: AllocationAudit
    exclusions: tuple[InstrumentExclusion, ...]
    proposal_reason: str

    def __post_init__(self) -> None:
        if self.eligible_execution_ts_ns.value < self.decision_ts_ns.value:
            raise ValueError("proposal execution eligibility cannot precede decision time")
        if self.quote_currency != Currency("USDT"):
            raise ValueError("initial Stage 5.4 proposals must be USDT-denominated")
        if not self.strategy_version.strip() or not self.universe_revision.strip():
            raise ValueError("proposal strategy and universe revisions must be nonempty")
        if self.completeness_status not in ("COMPLETE", "VALID_WITH_EXCLUSIONS"):
            raise ValueError("unsupported proposal completeness status")
        if self.proposal_validity != "VALID":
            raise ValueError("a constructed target proposal must be valid")
        if not self.proposal_reason.strip():
            raise ValueError("proposal reason must be nonempty")
        if not self.weights:
            raise ValueError("proposal must contain one target entry per configured instrument")
        if len(self.weights) != self.audit.configured_count:
            raise ValueError("proposal weight entries must match configured instrument count")
        ids = tuple(item[0] for item in self.weights)
        if ids != tuple(sorted(ids, key=str)) or len(ids) != len(set(ids)):
            raise ValueError("proposal weights must be unique and canonically ordered")
        decision_ref_ids = tuple(item[0] for item in self.decision_refs)
        if decision_ref_ids != tuple(sorted(decision_ref_ids, key=str)):
            raise ValueError("proposal decision references must be canonically ordered")
        if len(decision_ref_ids) != len(set(decision_ref_ids)):
            raise ValueError("proposal decision references must be unique")
        if not set(decision_ref_ids).issubset(set(ids)):
            raise ValueError("proposal decision references must belong to configured instruments")
        for _, decision_id, feature_result_id in self.decision_refs:
            for value in (decision_id, feature_result_id):
                if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                    raise ValueError("proposal decision references must contain SHA-256 identities")
        exclusion_ids = tuple(item.instrument_id for item in self.exclusions)
        if exclusion_ids != tuple(sorted(exclusion_ids, key=str)):
            raise ValueError("proposal exclusions must be canonically ordered")
        if len(exclusion_ids) != len(set(exclusion_ids)):
            raise ValueError("proposal exclusions must be unique")
        if any(weight.value < 0 for _, weight in self.weights):
            raise ValueError("proposal weights must be nonnegative")
        if not any(weight.value > 0 for _, weight in self.weights) and (
            self.audit.valid_count == 0 or self.audit.long_count != 0
        ):
            raise ValueError("an all-cash proposal requires valid signals and no LONG signal")
        if sum((weight.value for _, weight in self.weights), Decimal(0)) > Decimal(1):
            raise ValueError("proposal gross target exposure cannot exceed one")
        if self.audit.valid_count + self.audit.invalid_count != self.audit.eligible_count:
            raise ValueError("every eligible instrument must be valid or invalid")
        if self.audit.excluded_count != len(self.exclusions):
            raise ValueError("excluded count must match the exclusion ledger")
        if self.dataset_revisions != ((self.dataset_id, self.dataset_revision_id),):
            raise ValueError("initial proposal dataset revision manifest is inconsistent")
        for name in ("configuration_hash", "feature_lineage_digest", "proposal_id"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be lowercase SHA-256")
        expected = sha256(
            canonical_json_bytes(
                {
                    "strategy_id": self.strategy_id,
                    "strategy_version": self.strategy_version,
                    "decision_ts_ns": self.decision_ts_ns,
                    "snapshot_cutoff_ns": self.snapshot_cutoff_ns,
                    "eligible_execution_ts_ns": self.eligible_execution_ts_ns,
                    "quote_currency": self.quote_currency,
                    "dataset_id": self.dataset_id,
                    "dataset_revision_id": self.dataset_revision_id,
                    "dataset_revisions": self.dataset_revisions,
                    "configuration_hash": self.configuration_hash,
                    "universe_revision": self.universe_revision,
                    "completeness_policy": self.completeness_policy,
                    "completeness_status": self.completeness_status,
                    "proposal_validity": self.proposal_validity,
                    "weights": self.weights,
                    "decision_refs": self.decision_refs,
                    "feature_lineage_digest": self.feature_lineage_digest,
                    "audit": self.audit,
                    "exclusions": self.exclusions,
                    "proposal_reason": self.proposal_reason,
                }
            )
        ).hexdigest()
        if self.proposal_id != expected:
            raise ValueError("proposal content digest mismatch")

    @property
    def target_weights(self) -> tuple[tuple[InstrumentId, PortfolioWeight], ...]:
        return self.weights

    @property
    def instrument_decision_references(self) -> tuple[tuple[InstrumentId, str, str], ...]:
        return self.decision_refs

    @property
    def excluded_instruments(self) -> tuple[InstrumentExclusion, ...]:
        return self.exclusions

    @property
    def eligible_instrument_count(self) -> int:
        return self.audit.eligible_count

    @property
    def active_instrument_count(self) -> int:
        return self.audit.eligible_count

    @property
    def valid_instrument_count(self) -> int:
        return self.audit.valid_count

    @property
    def invalid_instrument_count(self) -> int:
        return self.audit.invalid_count

    @property
    def long_signal_count(self) -> int:
        return self.audit.long_count

    @property
    def flat_signal_count(self) -> int:
        return self.audit.flat_count

    @property
    def excluded_instrument_count(self) -> int:
        return self.audit.excluded_count


@dataclass(frozen=True, slots=True)
class ProposalOutcome:
    proposal: TargetPortfolioProposal | None
    audit: AllocationAudit
    exclusions: tuple[InstrumentExclusion, ...]
    rejection_reason_code: str | None = None

    def __post_init__(self) -> None:
        if self.proposal is None and not self.rejection_reason_code:
            raise ValueError("proposal-free outcome requires an explicit rejection reason")
        if self.proposal is not None and self.rejection_reason_code is not None:
            raise ValueError("successful proposal cannot carry a rejection reason")
        if self.audit.excluded_count != len(self.exclusions):
            raise ValueError("proposal outcome exclusion count does not match its ledger")
        ids = tuple(item.instrument_id for item in self.exclusions)
        if ids != tuple(sorted(ids, key=str)) or len(ids) != len(set(ids)):
            raise ValueError("proposal outcome exclusions must be unique and canonically ordered")


def classify_universe_member(
    member: UniverseInstrument,
    *,
    decision_ts_ns: TimestampNs,
    snapshot_cutoff_ns: TimestampNs,
    quote_currency: str,
) -> tuple[UniverseEligibility, str]:
    """Classify a configured member using only explicit point-in-time metadata."""
    if member.identity.quote_currency.code != quote_currency:
        return UniverseEligibility.QUOTE_INCOMPATIBLE, "QUOTE_CURRENCY_MISMATCH"
    metadata = member.metadata
    if metadata is None or not metadata.historical_evidence:
        return UniverseEligibility.UNKNOWN_STATUS, "HISTORICAL_ELIGIBILITY_EVIDENCE_UNAVAILABLE"
    if (
        metadata.knowledge_ts_ns is None
        or metadata.knowledge_ts_ns.value > decision_ts_ns.value
        or metadata.as_of_ingest_ns.value > snapshot_cutoff_ns.value
    ):
        return UniverseEligibility.UNKNOWN_STATUS, "METADATA_NOT_VISIBLE_AT_PIT_CUTOFF"
    if metadata.retracted:
        return UniverseEligibility.UNKNOWN_STATUS, "METADATA_REVISION_RETRACTED"
    if (
        metadata.delisted_at_ns is not None
        and metadata.delisted_at_ns.value <= decision_ts_ns.value
    ):
        return UniverseEligibility.DELISTED, "DELISTED_AT_DECISION"
    if metadata.status is InstrumentStatus.DELISTED:
        return UniverseEligibility.DELISTED, "METADATA_STATUS_DELISTED"
    if metadata.valid_to_ns is not None and metadata.valid_to_ns.value <= decision_ts_ns.value:
        return UniverseEligibility.UNKNOWN_STATUS, "METADATA_VALIDITY_INTERVAL_CLOSED"
    if metadata.valid_from_ns.value > decision_ts_ns.value or (
        metadata.listing_at_ns is not None and metadata.listing_at_ns.value > decision_ts_ns.value
    ):
        return UniverseEligibility.NOT_YET_LISTED, "NOT_YET_LISTED_AT_DECISION"
    if metadata.status is InstrumentStatus.HALTED:
        return UniverseEligibility.SUSPENDED, "METADATA_STATUS_HALTED"
    if metadata.status is InstrumentStatus.INACTIVE:
        return UniverseEligibility.INACTIVE, "METADATA_STATUS_INACTIVE"
    if metadata.status is not InstrumentStatus.ACTIVE:
        return UniverseEligibility.UNKNOWN_STATUS, "METADATA_STATUS_UNKNOWN"
    return UniverseEligibility.ELIGIBLE, "ELIGIBLE"


class MultiInstrumentProposalEngine:
    """Pure equal-weight allocator with instrument-isolated validation failures."""

    def __init__(
        self,
        *,
        quote_currency: str = "USDT",
        completeness_policy: CompletenessPolicy = CompletenessPolicy.STRICT_ALL_ELIGIBLE,
    ) -> None:
        if quote_currency.upper() != "USDT":
            raise ValueError("initial Stage 5.4 proposal engine is restricted to USDT quote")
        self.quote_currency = quote_currency.upper()
        self.completeness_policy = completeness_policy

    def propose(
        self,
        universe: tuple[UniverseInstrument, ...],
        decisions: tuple[StrategyDecision, ...],
        *,
        instrument_failures: tuple[InstrumentExclusion, ...] = (),
        strategy_id: str,
        strategy_version: str,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
        eligible_execution_ts_ns: TimestampNs,
        dataset_id: str,
        dataset_revision_id: str,
        configuration_hash: str,
        universe_revision: str,
    ) -> ProposalOutcome:
        if eligible_execution_ts_ns != next_daily_open_at_or_after(decision_ts_ns):
            raise ValueError("proposal must be eligible at the first UTC daily open after decision")
        ordered_universe = tuple(
            sorted(universe, key=lambda item: str(item.identity.instrument_id))
        )
        if not ordered_universe:
            return self._rejected(0, 0, 0, 0, 0, 0, (), "EMPTY_UNIVERSE")
        ids = tuple(item.identity.instrument_id for item in ordered_universe)
        if len(ids) != len(set(ids)):
            raise ValueError("configured universe contains duplicate instrument IDs")
        ordered_decisions = tuple(sorted(decisions, key=lambda item: str(item.instrument_id)))
        decision_ids = tuple(item.instrument_id for item in ordered_decisions)
        if len(decision_ids) != len(set(decision_ids)):
            raise ValueError("multiple strategy decisions supplied for one instrument")
        if any(item not in set(ids) for item in decision_ids):
            raise ValueError("strategy decision is outside the configured universe")
        failure_ids = tuple(item.instrument_id for item in instrument_failures)
        if len(failure_ids) != len(set(failure_ids)):
            raise ValueError("multiple strategy failures supplied for one instrument")
        if any(item not in set(ids) for item in failure_ids):
            raise ValueError("strategy failure is outside the configured universe")
        if set(decision_ids).intersection(failure_ids):
            raise ValueError("instrument cannot have both a decision and an evaluation failure")

        eligible: list[UniverseInstrument] = []
        exclusions: list[InstrumentExclusion] = []
        unknown: list[InstrumentExclusion] = []
        for member in ordered_universe:
            status, reason = classify_universe_member(
                member,
                decision_ts_ns=decision_ts_ns,
                snapshot_cutoff_ns=snapshot_cutoff_ns,
                quote_currency=self.quote_currency,
            )
            if status is UniverseEligibility.ELIGIBLE:
                eligible.append(member)
            else:
                exclusion = InstrumentExclusion(member.identity.instrument_id, reason, reason)
                exclusions.append(exclusion)
                if status is UniverseEligibility.UNKNOWN_STATUS:
                    unknown.append(exclusion)

        eligible_ids = {member.identity.instrument_id for member in eligible}
        if any(item not in eligible_ids for item in decision_ids):
            raise ValueError("strategy decision supplied for a universe-ineligible instrument")
        if any(item not in eligible_ids for item in failure_ids):
            raise ValueError("strategy failure supplied for a universe-ineligible instrument")
        by_id = {item.instrument_id: item for item in ordered_decisions}
        failures_by_id = {item.instrument_id: item for item in instrument_failures}
        valid_count = invalid_count = long_count = flat_count = 0
        long_ids: list[InstrumentId] = []
        for member in eligible:
            instrument_id = member.identity.instrument_id
            failure = failures_by_id.get(instrument_id)
            if failure is not None:
                invalid_count += 1
                exclusions.append(failure)
                continue
            decision = by_id.get(instrument_id)
            if decision is None:
                invalid_count += 1
                exclusions.append(
                    InstrumentExclusion(
                        instrument_id,
                        "MISSING_STRATEGY_DECISION",
                        "No strategy decision was supplied for this eligible instrument.",
                    )
                )
                continue
            if (
                decision.decision_ts_ns != decision_ts_ns
                or decision.eligible_execution_ts_ns != eligible_execution_ts_ns
                or str(decision.strategy_id) != strategy_id
                or decision.strategy_version != strategy_version
                or str(decision.dataset_id) != dataset_id
                or str(decision.dataset_revision_id) != dataset_revision_id
                or decision.configuration_hash != configuration_hash
                or member.metadata is None
                or decision.instrument_metadata_revision != member.metadata.revision_id
                or decision.universe_revision != universe_revision
            ):
                invalid_count += 1
                exclusions.append(
                    InstrumentExclusion(
                        instrument_id,
                        "DECISION_CONTEXT_MISMATCH",
                        "Strategy decision identity or point-in-time context "
                        "does not match proposal.",
                    )
                )
                continue
            if not decision.is_valid:
                invalid_count += 1
                exclusions.append(
                    InstrumentExclusion(
                        instrument_id,
                        decision.validity_reason_code or "INVALID_STRATEGY_DECISION",
                        decision.validity_reason or "Strategy decision is invalid.",
                        (decision.feature_result_id,),
                    )
                )
                continue
            valid_count += 1
            if decision.signal_direction is SignalDirection.LONG:
                long_count += 1
                long_ids.append(instrument_id)
            else:
                flat_count += 1

        audit = AllocationAudit(
            configured_count=len(ordered_universe),
            eligible_count=len(eligible),
            valid_count=valid_count,
            invalid_count=invalid_count,
            long_count=long_count,
            flat_count=flat_count,
            excluded_count=len(exclusions),
        )
        canonical_exclusions = tuple(sorted(exclusions, key=lambda item: str(item.instrument_id)))
        if unknown and self.completeness_policy is CompletenessPolicy.STRICT_ALL_ELIGIBLE:
            return ProposalOutcome(
                None,
                audit,
                canonical_exclusions,
                "UNIVERSE_COMPLETENESS_UNPROVEN",
            )
        if not eligible:
            return ProposalOutcome(
                None,
                audit,
                canonical_exclusions,
                "NO_ELIGIBLE_INSTRUMENTS",
            )
        # Valid FLAT signals are an instruction to hold cash. With no valid signal at
        # all there is nothing to act on, so no proposal is emitted.
        if not valid_count:
            return ProposalOutcome(None, audit, canonical_exclusions, "NO_VALID_LONG_INSTRUMENTS")

        weight = Decimal(0)
        if long_ids:
            raw_weight = Decimal(1) / Decimal(len(long_ids))
            weight = raw_weight.quantize(_WEIGHT_QUANTUM, rounding=ROUND_DOWN)
        if long_ids and weight <= 0:
            raise ArithmeticError("quantized equal weight is not positive")
        long_id_set = set(long_ids)
        weights = tuple(
            (
                member.identity.instrument_id,
                PortfolioWeight(
                    weight if member.identity.instrument_id in long_id_set else Decimal(0)
                ),
            )
            for member in ordered_universe
        )
        eligible_ids = {member.identity.instrument_id for member in eligible}
        decision_refs = tuple(
            (item.instrument_id, item.decision_id, item.feature_result_id)
            for item in ordered_decisions
            if item.instrument_id in eligible_ids
        )
        typed_strategy_id = StrategyId(strategy_id)
        typed_dataset_id = DatasetId(dataset_id)
        typed_dataset_revision_id = DatasetRevisionId(dataset_revision_id)
        dataset_revisions = ((typed_dataset_id, typed_dataset_revision_id),)
        quote_currency = Currency(self.quote_currency)
        completeness_status = "VALID_WITH_EXCLUSIONS" if canonical_exclusions else "COMPLETE"
        proposal_validity = "VALID"
        failed_feature_refs = tuple(
            (item.instrument_id, item.feature_result_refs)
            for item in canonical_exclusions
            if item.feature_result_refs
        )
        feature_lineage_digest = sha256(
            canonical_json_bytes(
                {"decision_refs": decision_refs, "failed_feature_refs": failed_feature_refs}
            )
        ).hexdigest()
        proposal_reason = "EQUAL_WEIGHT_VALID_LONG_ONLY" if long_ids else "ALL_CASH_NO_VALID_LONG"
        payload = {
            "strategy_id": typed_strategy_id,
            "strategy_version": strategy_version,
            "decision_ts_ns": decision_ts_ns,
            "snapshot_cutoff_ns": snapshot_cutoff_ns,
            "eligible_execution_ts_ns": eligible_execution_ts_ns,
            "quote_currency": quote_currency,
            "dataset_id": typed_dataset_id,
            "dataset_revision_id": typed_dataset_revision_id,
            "dataset_revisions": dataset_revisions,
            "configuration_hash": configuration_hash,
            "universe_revision": universe_revision,
            "completeness_policy": self.completeness_policy,
            "completeness_status": completeness_status,
            "proposal_validity": proposal_validity,
            "weights": weights,
            "decision_refs": decision_refs,
            "feature_lineage_digest": feature_lineage_digest,
            "audit": audit,
            "exclusions": canonical_exclusions,
            "proposal_reason": proposal_reason,
        }
        proposal = TargetPortfolioProposal(
            proposal_id=sha256(canonical_json_bytes(payload)).hexdigest(),
            strategy_id=typed_strategy_id,
            strategy_version=strategy_version,
            decision_ts_ns=decision_ts_ns,
            snapshot_cutoff_ns=snapshot_cutoff_ns,
            eligible_execution_ts_ns=eligible_execution_ts_ns,
            quote_currency=quote_currency,
            dataset_id=typed_dataset_id,
            dataset_revision_id=typed_dataset_revision_id,
            dataset_revisions=dataset_revisions,
            configuration_hash=configuration_hash,
            universe_revision=universe_revision,
            completeness_policy=self.completeness_policy,
            completeness_status=completeness_status,
            proposal_validity=proposal_validity,
            weights=weights,
            decision_refs=decision_refs,
            feature_lineage_digest=feature_lineage_digest,
            audit=audit,
            exclusions=canonical_exclusions,
            proposal_reason=proposal_reason,
        )
        return ProposalOutcome(proposal, audit, canonical_exclusions)

    @staticmethod
    def _rejected(
        configured: int,
        eligible: int,
        valid: int,
        invalid: int,
        long: int,
        flat: int,
        exclusions: tuple[InstrumentExclusion, ...],
        reason: str,
    ) -> ProposalOutcome:
        audit = AllocationAudit(configured, eligible, valid, invalid, long, flat, len(exclusions))
        return ProposalOutcome(None, audit, exclusions, reason)


class MultiInstrumentStrategyEngine:
    """Evaluate each instrument independently without sharing mutable strategy state."""

    def __init__(self, registry: StrategyRegistry) -> None:
        self._registry = registry

    def evaluate(self, contexts: tuple[StrategyContext, ...]) -> MultiInstrumentEvaluation:
        """Return decisions and instrument-local failures without synthetic feature values."""
        ordered = tuple(sorted(contexts, key=lambda item: str(item.instrument_id)))
        instrument_ids = tuple(item.instrument_id for item in ordered)
        if len(instrument_ids) != len(set(instrument_ids)):
            raise ValueError("multiple strategy contexts supplied for one instrument")
        if ordered:
            reference = ordered[0]
            if any(
                context.strategy_id != reference.strategy_id
                or context.strategy_version != reference.strategy_version
                or context.decision_ts_ns != reference.decision_ts_ns
                or context.eligible_execution_ts_ns != reference.eligible_execution_ts_ns
                for context in ordered[1:]
            ):
                raise ValueError("one evaluation batch must share strategy and decision boundary")
        decisions: list[StrategyDecision] = []
        failures: list[InstrumentExclusion] = []
        for context in ordered:
            self._registry.get(str(context.strategy_id), context.strategy_version)
            try:
                decision = self._registry.evaluate(context)
            except StrategyValidationError as exc:
                failures.append(
                    InstrumentExclusion(
                        context.instrument_id,
                        "STRATEGY_INPUT_INVALID",
                        str(exc),
                        tuple(
                            sorted(
                                result.feature_result_id
                                for result in getattr(context, "feature_results", ())
                            )
                        ),
                    )
                )
            else:
                decisions.append(decision)
        return MultiInstrumentEvaluation(
            decisions=tuple(decisions),
            failures=tuple(failures),
        )

    def evaluate_after_barrier(
        self,
        barrier: SimulationBarrier,
        contexts: tuple[StrategyContext, ...],
    ) -> MultiInstrumentEvaluation:
        """Evaluate one cross-section only after Stage 4 completes its daily barrier."""
        if barrier.status is not BarrierStatus.COMPLETED:
            raise ValueError("multi-instrument evaluation requires a completed scheduler barrier")
        if any(context.decision_ts_ns != barrier.boundary for context in contexts):
            raise ValueError("strategy context decision time does not match completed barrier")
        return self.evaluate(contexts)
