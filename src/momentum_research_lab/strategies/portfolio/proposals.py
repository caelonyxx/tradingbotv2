"""Immutable, content-addressed target portfolio proposals."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256

from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    StrategyId,
)
from momentum_research_lab.domain.primitives import Currency, PortfolioWeight, TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class ProposalStatus(StrEnum):
    PROPOSED = "PROPOSED"
    NO_ELIGIBLE_INSTRUMENTS = "NO_ELIGIBLE_INSTRUMENTS"
    NO_VALID_LONG_SIGNALS = "NO_VALID_LONG_SIGNALS"


@dataclass(frozen=True, slots=True)
class InstrumentExclusion:
    instrument_id: InstrumentId
    status: str
    reason_code: str
    reason: str
    decision_id: str | None = None

    def __post_init__(self) -> None:
        if not self.status.strip() or not self.reason_code.strip() or not self.reason.strip():
            raise ValueError("instrument exclusion requires status and structured reason")


@dataclass(frozen=True, slots=True)
class InstrumentDecisionReference:
    instrument_id: InstrumentId
    decision_id: str
    validity_status: str
    signal_direction: str | None

    def __post_init__(self) -> None:
        if not self.decision_id or not self.validity_status:
            raise ValueError("decision reference fields must be nonempty")


@dataclass(frozen=True, slots=True)
class TargetPortfolioProposal:
    proposal_id: str
    strategy_id: StrategyId
    strategy_version: str
    decision_ts_ns: TimestampNs
    eligible_execution_ts_ns: TimestampNs
    quote_currency: Currency
    universe_revision: str
    completeness_policy: str
    completeness_status: str
    proposal_validity: str
    target_weights: tuple[tuple[InstrumentId, PortfolioWeight], ...]
    active_instrument_count: int
    eligible_instrument_count: int
    valid_instrument_count: int
    invalid_instrument_count: int
    long_signal_count: int
    flat_signal_count: int
    excluded_instruments: tuple[InstrumentExclusion, ...]
    instrument_decision_references: tuple[InstrumentDecisionReference, ...]
    feature_lineage_digest: str
    dataset_revisions: tuple[tuple[DatasetId, DatasetRevisionId], ...]
    configuration_hash: str
    proposal_reason: str

    def __post_init__(self) -> None:
        if self.eligible_execution_ts_ns.value < self.decision_ts_ns.value:
            raise ValueError("execution eligibility cannot precede decision")
        if not self.strategy_version.strip() or not self.universe_revision.strip():
            raise ValueError("proposal strategy and universe versions must be nonempty")
        if not self.proposal_reason.strip():
            raise ValueError("proposal reason must be nonempty")
        if self.proposal_validity != "VALID":
            raise ValueError("a constructed proposal must have VALID proposal status")
        if self.completeness_status not in ("COMPLETE", "VALID_WITH_EXCLUSIONS"):
            raise ValueError("unsupported proposal completeness status")
        if self.completeness_policy != "STAGE1_EXCLUDE_INVALID_INSTRUMENT":
            raise ValueError("unsupported completeness policy")
        ids = tuple(item[0] for item in self.target_weights)
        if ids != tuple(sorted(ids, key=str)) or len(ids) != len(set(ids)):
            raise ValueError("target weights must be unique and canonically ordered")
        if any(weight.value < 0 for _, weight in self.target_weights):
            raise ValueError("short or negative target weights are prohibited")
        gross = sum((weight.value.copy_abs() for _, weight in self.target_weights), Decimal(0))
        if gross > Decimal(1):
            raise ValueError("gross target exposure exceeds one")
        if self.long_signal_count > 0 and gross != Decimal(1):
            raise ValueError("valid LONG proposals must allocate exactly 100% gross exposure")
        if self.eligible_instrument_count != self.active_instrument_count:
            raise ValueError("eligible count must match active PIT universe count")
        if self.valid_instrument_count != self.long_signal_count + self.flat_signal_count:
            raise ValueError("valid count must equal LONG plus FLAT counts")
        if (
            self.long_signal_count + self.flat_signal_count + self.invalid_instrument_count
            != self.active_instrument_count
        ):
            raise ValueError("active count must reconcile to valid and invalid instruments")
        excluded_ids = tuple(item.instrument_id for item in self.excluded_instruments)
        if excluded_ids != tuple(sorted(excluded_ids, key=str)):
            raise ValueError("excluded instruments must be canonically ordered")
        if len(excluded_ids) != len(set(excluded_ids)):
            raise ValueError("excluded instruments must be unique")
        reference_ids = tuple(item.instrument_id for item in self.instrument_decision_references)
        if reference_ids != tuple(sorted(reference_ids, key=str)):
            raise ValueError("decision references must be canonically ordered")
        if len(reference_ids) != len(set(reference_ids)):
            raise ValueError("decision references must be unique")
        if self.dataset_revisions != tuple(
            sorted(set(self.dataset_revisions), key=lambda pair: (str(pair[0]), str(pair[1])))
        ):
            raise ValueError("dataset revisions must be unique and canonically ordered")
        for name in ("feature_lineage_digest", "configuration_hash"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be lowercase SHA-256")
        if min(
            self.active_instrument_count,
            self.eligible_instrument_count,
            self.valid_instrument_count,
            self.invalid_instrument_count,
            self.long_signal_count,
            self.flat_signal_count,
        ) < 0:
            raise ValueError("proposal counts must be nonnegative")
        payload = {
            name: getattr(self, name)
            for name in self.__dataclass_fields__
            if name != "proposal_id"
        }
        if self.proposal_id != sha256(canonical_json_bytes(payload)).hexdigest():
            raise ValueError("proposal content digest mismatch")

    @classmethod
    def create(cls, **values: object) -> TargetPortfolioProposal:
        payload = dict(values)
        payload.pop("proposal_id", None)
        digest = sha256(canonical_json_bytes(payload)).hexdigest()
        return cls(proposal_id=digest, **payload)  # type: ignore[arg-type]


@dataclass(frozen=True, slots=True)
class ProposalBuildResult:
    status: ProposalStatus
    proposal: TargetPortfolioProposal | None
    reason: str

    def __post_init__(self) -> None:
        if (self.status is ProposalStatus.PROPOSED) != (self.proposal is not None):
            raise ValueError("only PROPOSED result may contain a proposal")
        if not self.reason.strip():
            raise ValueError("proposal build result requires a reason")
