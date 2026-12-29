"""Deterministic decision-close rebalance planning from Stage 5 proposals."""

from decimal import Decimal
from hashlib import sha256
from typing import Protocol

from momentum_research_lab.domain.enums import InstrumentStatus, OrderSide
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    RunId,
)
from momentum_research_lab.domain.instruments import InstrumentIdentity, InstrumentMetadataRecord
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Quantity, TimestampNs
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.errors import (
    InconsistentDecisionBoundaryError,
    InvalidProposalError,
    UnsupportedHistoricalConstraintsError,
)
from momentum_research_lab.execution.order_intent import create_order_intent
from momentum_research_lab.execution.precision import (
    resolve_market_constraints,
    validate_market_order,
)
from momentum_research_lab.execution.prices import DecisionPrice
from momentum_research_lab.execution.rebalance import (
    PlanningRejection,
    PlanningRejectionCode,
    RebalancePlan,
)
from momentum_research_lab.execution.sizing import order_delta, target_quantity
from momentum_research_lab.execution.target_resolver import (
    resolve_current_quantities,
    resolve_target_weights,
)
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.account import AccountStatus, PortfolioAccount
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.strategies.momentum_28d.timing import next_daily_open_at_or_after
from momentum_research_lab.strategies.multi_instrument import TargetPortfolioProposal


class InstrumentMetadataLookup(Protocol):
    def lookup(
        self,
        instrument_id: InstrumentId,
        *,
        valid_at_ns: TimestampNs,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> InstrumentMetadataRecord | None: ...


def dataset_revision_reference(dataset_id: DatasetId, revision_id: DatasetRevisionId) -> str:
    return f"{dataset_id}:{revision_id}"


def _constraint_rejection(
    instrument_id: InstrumentId,
    reason: str,
    metadata_revision_id: str,
) -> PlanningRejection:
    lowered = reason.lower()
    if "insufficient cash" in lowered:
        code = PlanningRejectionCode.INSUFFICIENT_CASH
    elif "minimum quantity" in lowered:
        code = PlanningRejectionCode.BELOW_MINIMUM_QUANTITY
    elif "minimum notional" in lowered:
        code = PlanningRejectionCode.BELOW_MINIMUM_NOTIONAL
    elif "maximum quantity" in lowered:
        code = PlanningRejectionCode.ABOVE_MAXIMUM_QUANTITY
    elif "maximum notional" in lowered:
        code = PlanningRejectionCode.ABOVE_MAXIMUM_NOTIONAL
    else:
        code = PlanningRejectionCode.INVALID_QUANTITY_STEP
    return PlanningRejection(instrument_id, code, reason, metadata_revision_id)


class RebalancePlanner:
    """Pure planner: it creates intents but never mutates account state or proposal."""

    def plan(
        self,
        proposal: TargetPortfolioProposal,
        account: PortfolioAccount,
        snapshot: AccountSnapshot,
        decision_prices: dict[InstrumentId, DecisionPrice],
        metadata_lookup: InstrumentMetadataLookup,
        identities: dict[InstrumentId, InstrumentIdentity],
        run_id: RunId,
        config: ExecutionConfig,
    ) -> RebalancePlan:
        self._validate_inputs(proposal, account, snapshot)
        targets = resolve_target_weights(proposal)
        current = resolve_current_quantities(snapshot)
        relevant_ids = sorted(
            {key for key, value in targets.items() if value > 0}.union(current),
            key=str,
        )
        sells: list[OrderIntent] = []
        buys: list[OrderIntent] = []
        rejections: list[PlanningRejection] = []
        for instrument_id in relevant_ids:
            target_weight = targets.get(instrument_id, Decimal(0))
            current_quantity = current.get(instrument_id, Decimal(0))
            identity = identities.get(instrument_id)
            if identity is None:
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.INVALID_INSTRUMENT,
                        "canonical instrument identity is unavailable",
                    )
                )
                continue
            if (
                identity.instrument_id != instrument_id
                or identity.quote_currency != account.account_currency
                or str(identity.venue_id) != "binance_spot"
            ):
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.INVALID_INSTRUMENT,
                        "instrument identity or account quote currency is inconsistent",
                    )
                )
                continue
            decision_price = decision_prices.get(instrument_id)
            if decision_price is None:
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.MISSING_DECISION_PRICE,
                        "decision-time completed close is unavailable",
                    )
                )
                continue
            if decision_price.timestamp_ns != proposal.decision_ts_ns:
                raise InconsistentDecisionBoundaryError(
                    f"decision price timestamp mismatch for {instrument_id}"
                )
            if decision_price.dataset_revision_id != proposal.dataset_revision_id:
                raise InconsistentDecisionBoundaryError(
                    f"decision price revision mismatch for {instrument_id}"
                )
            metadata = metadata_lookup.lookup(
                instrument_id,
                valid_at_ns=proposal.eligible_execution_ts_ns,
                decision_ts_ns=proposal.decision_ts_ns,
                snapshot_cutoff_ns=proposal.snapshot_cutoff_ns,
            )
            if metadata is None or metadata.retracted:
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
                        "time-valid historical instrument metadata is unavailable",
                    )
                )
                continue
            if (
                metadata.knowledge_ts_ns is None
                or metadata.knowledge_ts_ns.value > proposal.decision_ts_ns.value
                or metadata.as_of_ingest_ns.value > proposal.snapshot_cutoff_ns.value
                or metadata.valid_from_ns.value > proposal.eligible_execution_ts_ns.value
                or (
                    metadata.valid_to_ns is not None
                    and metadata.valid_to_ns.value <= proposal.eligible_execution_ts_ns.value
                )
            ):
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
                        "metadata fails decision-time PIT or execution valid-time checks",
                        metadata.revision_id,
                    )
                )
                continue
            if metadata.status is not InstrumentStatus.ACTIVE:
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.INACTIVE_INSTRUMENT,
                        f"instrument status is {metadata.status.value}",
                        metadata.revision_id,
                    )
                )
                continue
            if (
                metadata.listing_at_ns is not None
                and metadata.listing_at_ns.value > proposal.eligible_execution_ts_ns.value
            ) or (
                metadata.delisted_at_ns is not None
                and metadata.delisted_at_ns.value <= proposal.eligible_execution_ts_ns.value
            ):
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.INACTIVE_INSTRUMENT,
                        "instrument is not listed and active at the execution boundary",
                        metadata.revision_id,
                    )
                )
                continue
            try:
                constraints = resolve_market_constraints(metadata)
            except UnsupportedHistoricalConstraintsError as exc:
                rejections.append(
                    PlanningRejection(
                        instrument_id,
                        PlanningRejectionCode.UNKNOWN_HISTORICAL_CONSTRAINTS,
                        str(exc),
                        metadata.revision_id,
                    )
                )
                continue
            desired = target_quantity(
                target_weight, snapshot.nav.amount, decision_price.price, constraints.quantity_step
            )
            delta = desired - current_quantity
            if delta == 0:
                continue
            quantity = order_delta(desired, current_quantity, constraints.quantity_step)
            if quantity == 0:
                continue
            side = OrderSide.BUY if delta > 0 else OrderSide.SELL
            reason = validate_market_order(quantity, decision_price.price, constraints)
            if reason is not None:
                rejections.append(
                    _constraint_rejection(instrument_id, reason, metadata.revision_id)
                )
                continue
            intent = create_order_intent(
                account_id=account.account_id,
                proposal=proposal,
                run_id=run_id,
                identity=identity,
                side=side,
                quantity=Quantity(quantity),
                target_quantity=Quantity(desired),
                current_quantity=current_quantity,
                decision_price=decision_price.price,
                quantity_step=Quantity(constraints.quantity_step),
                metadata_revision_id=metadata.revision_id,
                execution_model_id=config.execution_model_id,
                minimum_quantity=(
                    None
                    if constraints.minimum_quantity is None
                    else Quantity(constraints.minimum_quantity)
                ),
                maximum_quantity=(
                    None
                    if constraints.maximum_quantity is None
                    else Quantity(constraints.maximum_quantity)
                ),
                minimum_notional=constraints.minimum_notional,
                maximum_notional=constraints.maximum_notional,
                same_timestamp_phase_ordered=(
                    proposal.eligible_execution_ts_ns == proposal.decision_ts_ns
                ),
            )
            (buys if side is OrderSide.BUY else sells).append(intent)
        ordered_sells = tuple(sorted(sells, key=lambda item: str(item.instrument_id)))
        ordered_buys = tuple(sorted(buys, key=lambda item: str(item.instrument_id)))
        ordered_rejections = tuple(sorted(rejections, key=lambda item: str(item.instrument_id)))
        plan_payload = {
            "account_id": account.account_id,
            "proposal_id": proposal.proposal_id,
            "decision_ts_ns": proposal.decision_ts_ns,
            "eligible_execution_ts_ns": proposal.eligible_execution_ts_ns,
            "same_timestamp_phase_ordered": (
                proposal.eligible_execution_ts_ns == proposal.decision_ts_ns
            ),
            "dataset_revision_id": proposal.dataset_revision_id,
            "sell_intents": ordered_sells,
            "buy_intents": ordered_buys,
            "rejections": ordered_rejections,
            "decision_nav": snapshot.nav.amount,
            "configuration_hash": proposal.configuration_hash,
        }
        plan_id = sha256(canonical_json_bytes(plan_payload)).hexdigest()
        return RebalancePlan(
            plan_id,
            account.account_id,
            proposal.proposal_id,
            proposal.decision_ts_ns,
            proposal.eligible_execution_ts_ns,
            str(proposal.dataset_revision_id),
            ordered_sells,
            ordered_buys,
            ordered_rejections,
            snapshot.nav.amount,
            account.account_currency,
            proposal.configuration_hash,
            same_timestamp_phase_ordered=(
                proposal.eligible_execution_ts_ns == proposal.decision_ts_ns
            ),
        )

    @staticmethod
    def _validate_inputs(
        proposal: TargetPortfolioProposal,
        account: PortfolioAccount,
        snapshot: AccountSnapshot,
    ) -> None:
        if proposal.proposal_validity != "VALID" or proposal.completeness_status not in (
            "COMPLETE",
            "VALID_WITH_EXCLUSIONS",
        ):
            raise InvalidProposalError("proposal is invalid or incomplete")
        if account.status is not AccountStatus.ACTIVE:
            raise InvalidProposalError("portfolio account is not active")
        if proposal.quote_currency != account.account_currency:
            raise InconsistentDecisionBoundaryError("proposal and account currencies differ")
        if snapshot.cash.currency != account.account_currency:
            raise InconsistentDecisionBoundaryError("snapshot cash currency differs from account")
        if snapshot.nav.currency != account.account_currency:
            raise InconsistentDecisionBoundaryError("snapshot NAV currency differs from account")
        if snapshot.timestamp_ns != proposal.decision_ts_ns:
            raise InconsistentDecisionBoundaryError(
                "snapshot and proposal decision timestamps differ"
            )
        if proposal.eligible_execution_ts_ns != next_daily_open_at_or_after(
            proposal.decision_ts_ns
        ):
            raise InconsistentDecisionBoundaryError(
                "proposal is not eligible at the first UTC daily open at or after decision"
            )
        if snapshot.valuation_status != "VALID":
            raise InconsistentDecisionBoundaryError(
                "rebalance requires strict decision-time valuation"
            )
        expected_revision = dataset_revision_reference(
            proposal.dataset_id, proposal.dataset_revision_id
        )
        if expected_revision not in snapshot.dataset_revision_references:
            raise InconsistentDecisionBoundaryError(
                "account snapshot dataset revision does not match proposal"
            )
        if snapshot.nav.amount <= 0:
            raise InconsistentDecisionBoundaryError("decision-time NAV must be positive")
