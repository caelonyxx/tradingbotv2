"""Portfolio optimization and risk-control interfaces."""

from momentum_research_lab.optimization.alpha import (
    AlphaValidity,
    ExpectedReturnEstimate,
    align_expected_returns,
)
from momentum_research_lab.optimization.constraints import (
    AllocationWeight,
    ConstraintCategory,
    ConstraintConfiguration,
    ConstraintEvaluationInput,
    ConstraintEvaluationReport,
    ConstraintOutcome,
    ConstraintResult,
    ConstraintRule,
    ConstraintSeverity,
    ConstraintStatus,
    InfeasibilityIssue,
    InfeasibilityReport,
    InstrumentEligibility,
    InstrumentTransitionCost,
    LiquidityCapacity,
    PortfolioConstraintEvaluator,
    TransitionCostEstimate,
    TurnoverConvention,
)
from momentum_research_lab.optimization.contracts import ConstraintUnit
from momentum_research_lab.optimization.costs import transition_cost_estimate_from_stage6_terms
from momentum_research_lab.optimization.covariance import (
    CovarianceDiagnostics,
    CovarianceEstimate,
    CovarianceEstimatorConfig,
    MissingDataPolicy,
    ReturnObservation,
    estimate_covariance,
    regularize_covariance,
)
from momentum_research_lab.optimization.eligibility import build_instrument_eligibility
from momentum_research_lab.optimization.returns import (
    PriceObservation,
    ReturnEstimatorConfig,
    estimate_returns,
)
from momentum_research_lab.optimization.risk import PortfolioRiskMetrics, calculate_portfolio_risk

__all__ = [
    "AllocationWeight",
    "AlphaValidity",
    "ExpectedReturnEstimate",
    "align_expected_returns",
    "build_instrument_eligibility",
    "ConstraintCategory",
    "ConstraintConfiguration",
    "ConstraintEvaluationInput",
    "ConstraintEvaluationReport",
    "ConstraintOutcome",
    "ConstraintResult",
    "ConstraintRule",
    "ConstraintSeverity",
    "ConstraintStatus",
    "ConstraintUnit",
    "CovarianceDiagnostics",
    "CovarianceEstimate",
    "CovarianceEstimatorConfig",
    "estimate_covariance",
    "InfeasibilityIssue",
    "InfeasibilityReport",
    "InstrumentEligibility",
    "InstrumentTransitionCost",
    "LiquidityCapacity",
    "MissingDataPolicy",
    "PortfolioConstraintEvaluator",
    "PortfolioRiskMetrics",
    "PriceObservation",
    "ReturnEstimatorConfig",
    "estimate_returns",
    "regularize_covariance",
    "ReturnObservation",
    "calculate_portfolio_risk",
    "TransitionCostEstimate",
    "TurnoverConvention",
    "transition_cost_estimate_from_stage6_terms",
]
