"""Immutable simulated fills with complete execution provenance."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import LiquidityFlag
from momentum_research_lab.domain.identifiers import DatasetRevisionId, EventId
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Price
from momentum_research_lab.execution.costs.attribution import ExecutionCostReport


@dataclass(frozen=True, slots=True)
class SimulatedFill:
    fill: Fill
    reference_price: Price
    market_data_event_id: EventId
    execution_model_id: str
    execution_model_version: str
    idempotency_key: str
    dataset_revision_id: DatasetRevisionId
    cost_report: ExecutionCostReport

    def __post_init__(self) -> None:
        if not self.execution_model_id.strip() or not self.execution_model_version.strip():
            raise ValueError("fill model identity must be nonempty")
        if not self.idempotency_key.strip():
            raise ValueError("fill idempotency key must be nonempty")
        if self.cost_report.fill_id != self.fill.fill_id:
            raise ValueError("cost report and simulated fill identity differ")
        if self.cost_report.order_id != self.fill.order_id:
            raise ValueError("cost report and simulated order identity differ")
        if self.cost_report.fill_quantity != self.fill.fill_quantity:
            raise ValueError("cost report and fill quantity differ")
        if self.cost_report.fill_price != self.fill.fill_price:
            raise ValueError("cost report and fill price differ")
        if self.fill.liquidity_flag is not LiquidityFlag.TAKER:
            raise ValueError("assumed market-order fill must be explicitly labeled TAKER")
        if self.cost_report.commission_amount != self.fill.fee:
            raise ValueError("fill commission must equal attributed commission")
