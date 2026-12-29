"""Decomposed execution-cost models, attribution and validation."""

from momentum_research_lab.execution.costs.attribution import (
    ExecutionCostReport,
    OpportunityCostEstimate,
    build_execution_cost_report,
    calculate_opportunity_cost,
)
from momentum_research_lab.execution.costs.base import (
    CostComponent,
    CostRateAssumption,
    CostStatus,
    PriceAdjustmentResult,
)
from momentum_research_lab.execution.costs.commission import BpsCommissionModel, CommissionModel
from momentum_research_lab.execution.costs.cost_models import (
    ExecutionCostEngine,
    ExecutionCostScenario,
    ExecutionCostScenarioName,
    ExecutionCostTerms,
)
from momentum_research_lab.execution.costs.implementation_shortfall import (
    ImplementationShortfall,
    calculate_implementation_shortfall,
)
from momentum_research_lab.execution.costs.market_impact import (
    MarketImpactModel,
    NoMarketImpactAssumption,
)
from momentum_research_lab.execution.costs.slippage import (
    FixedAdverseSlippageModel,
    SlippageModel,
)
from momentum_research_lab.execution.costs.spread import SpreadModel, UnavailableSpreadModel
from momentum_research_lab.execution.costs.validation import validate_execution_cost_report

__all__ = [
    "BpsCommissionModel",
    "CommissionModel",
    "CostComponent",
    "CostRateAssumption",
    "CostStatus",
    "ExecutionCostEngine",
    "ExecutionCostReport",
    "ExecutionCostScenario",
    "ExecutionCostScenarioName",
    "ExecutionCostTerms",
    "FixedAdverseSlippageModel",
    "ImplementationShortfall",
    "MarketImpactModel",
    "NoMarketImpactAssumption",
    "OpportunityCostEstimate",
    "PriceAdjustmentResult",
    "SlippageModel",
    "SpreadModel",
    "UnavailableSpreadModel",
    "build_execution_cost_report",
    "calculate_implementation_shortfall",
    "calculate_opportunity_cost",
    "validate_execution_cost_report",
]
