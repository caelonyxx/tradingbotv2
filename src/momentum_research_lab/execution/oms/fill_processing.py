"""Construct immutable, cost-attributed fills from exact eligible open observations."""

from hashlib import sha256

from momentum_research_lab.domain.enums import LiquidityFlag
from momentum_research_lab.domain.identifiers import EventId, FillId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Quantity
from momentum_research_lab.execution.costs.attribution import build_execution_cost_report
from momentum_research_lab.execution.costs.cost_models import ExecutionCostEngine
from momentum_research_lab.execution.oms.fill_models import FillAllocation
from momentum_research_lab.execution.oms.fills import SimulatedFill
from momentum_research_lab.execution.oms.order_records import OrderRecord
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


def build_simulated_fill(
    order: OrderRecord,
    allocation: FillAllocation,
    execution_price: ExecutionPrice,
    identity: InstrumentIdentity,
    cost_engine: ExecutionCostEngine,
    *,
    fill_sequence: int,
    model_id: str,
    model_version: str,
) -> SimulatedFill:
    """Price one fill from next-open only and calculate its fee exactly once."""
    intent = order.intent
    if isinstance(fill_sequence, bool) or not isinstance(fill_sequence, int) or fill_sequence < 1:
        raise ValueError("fill sequence must be a positive integer")
    if not model_id.strip() or not model_version.strip():
        raise ValueError("fill model identity must be nonempty")
    if execution_price.timestamp_ns.value != order.eligible_at_ns.value:
        raise ValueError("fill requires the exact eligible next-open timestamp")
    if intent.dataset_revision_id != execution_price.dataset_revision_id:
        raise ValueError("fill dataset revision differs from accepted order")
    if identity.instrument_id != intent.instrument_id:
        raise ValueError("fill instrument identity differs from accepted order")
    if intent.decision_reference_price is None:
        raise ValueError("accepted order lacks decision reference price")
    if allocation.quantity.amount > order.leaves_quantity.amount:
        raise ValueError("fill allocation exceeds accepted leaves quantity")
    terms = cost_engine.calculate_fill_terms(
        allocation.quantity, execution_price.price, intent.side, identity.quote_currency
    )
    event_id = EventId(execution_price.market_data_event_id)
    payload = {
        "order_id": str(order.order_id),
        "fill_sequence": fill_sequence,
        "quantity": allocation.quantity,
        "reference_price": execution_price.price,
        "fill_price": terms.fill_price,
        "timestamp_ns": execution_price.timestamp_ns,
        "market_data_event_id": execution_price.market_data_event_id,
        "dataset_revision_id": execution_price.dataset_revision_id,
        "model_id": model_id,
        "model_version": model_version,
    }
    digest = sha256(canonical_json_bytes(payload)).hexdigest()
    fill_id = FillId(digest)
    fill = Fill(
        fill_id,
        order.order_id,
        intent.instrument_id,
        intent.side,
        allocation.quantity,
        terms.fill_price,
        terms.commission.amount,
        identity.quote_currency,
        execution_price.timestamp_ns,
        LiquidityFlag.TAKER,
    )
    report = build_execution_cost_report(
        order_id=order.order_id,
        fill_id=fill_id,
        instrument_id=intent.instrument_id,
        side=intent.side,
        fill_quantity=allocation.quantity,
        decision_reference_price=intent.decision_reference_price,
        terms=terms,
    )
    return SimulatedFill(
        fill,
        execution_price.price,
        event_id,
        model_id,
        model_version,
        f"fill:{digest}",
        execution_price.dataset_revision_id,
        report,
    )
