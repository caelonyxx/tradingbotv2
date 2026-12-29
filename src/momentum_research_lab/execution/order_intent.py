"""Deterministic Stage 2 OrderIntent construction for Stage 6 planning."""

from decimal import Decimal
from hashlib import sha256

from momentum_research_lab.domain.enums import OrderSide, OrderType
from momentum_research_lab.domain.identifiers import OrderId, RunId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import Price, Quantity
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.strategies.multi_instrument import TargetPortfolioProposal


def create_order_intent(
    *,
    account_id: str,
    proposal: TargetPortfolioProposal,
    run_id: RunId,
    identity: InstrumentIdentity,
    side: OrderSide,
    quantity: Quantity,
    target_quantity: Quantity,
    current_quantity: Decimal,
    decision_price: Price,
    quantity_step: Quantity,
    metadata_revision_id: str,
    execution_model_id: str,
    minimum_quantity: Quantity | None,
    maximum_quantity: Quantity | None,
    minimum_notional: Decimal | None,
    maximum_notional: Decimal | None,
) -> OrderIntent:
    payload = {
        "account_id": account_id,
        "proposal_id": proposal.proposal_id,
        "instrument_id": identity.instrument_id,
        "side": side,
        "requested_quantity": quantity,
        "target_quantity": target_quantity,
        "current_quantity": current_quantity,
        "decision_price": decision_price,
        "decision_ts_ns": proposal.decision_ts_ns,
        "eligible_execution_ts_ns": proposal.eligible_execution_ts_ns,
        "metadata_revision_id": metadata_revision_id,
        "execution_model_id": execution_model_id,
        "configuration_hash": proposal.configuration_hash,
        "dataset_revision_id": proposal.dataset_revision_id,
        "minimum_quantity": minimum_quantity,
        "maximum_quantity": maximum_quantity,
        "minimum_notional": minimum_notional,
        "maximum_notional": maximum_notional,
    }
    digest = sha256(canonical_json_bytes(payload)).hexdigest()
    return OrderIntent(
        order_id=OrderId(digest),
        instrument_id=identity.instrument_id,
        side=side,
        order_type=OrderType.MARKET,
        requested_quantity=quantity,
        decision_ts_ns=proposal.decision_ts_ns,
        strategy_id=proposal.strategy_id,
        run_id=run_id,
        account_id=account_id,
        strategy_version=proposal.strategy_version,
        proposal_id=proposal.proposal_id,
        venue_id=identity.venue_id,
        target_quantity=target_quantity,
        current_quantity=current_quantity,
        decision_reference_price=decision_price,
        eligible_execution_timestamp_ns=proposal.eligible_execution_ts_ns,
        quantity_step=quantity_step,
        metadata_revision_id=metadata_revision_id,
        execution_model_id=execution_model_id,
        configuration_hash=proposal.configuration_hash,
        dataset_revision_id=proposal.dataset_revision_id,
        idempotency_key=digest,
        minimum_quantity=minimum_quantity,
        maximum_quantity=maximum_quantity,
        minimum_notional=minimum_notional,
        maximum_notional=maximum_notional,
    )
