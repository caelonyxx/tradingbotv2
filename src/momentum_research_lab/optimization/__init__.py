"""Portfolio optimization and risk-control interfaces."""

from momentum_research_lab.optimization.alpha import AlphaEstimate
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
from momentum_research_lab.optimization.costs import transition_cost_estimate_from_stage6_terms
from momentum_research_lab.optimization.covariance import (
    CovarianceConfig,
    CovarianceDiagnostics,
    CovarianceEstimate,
    CovarianceEstimationError,
    CovarianceFailureCode,
    CovarianceRegularization,
    MissingDataPolicy,
    SampleCovarianceEstimator,
)
from momentum_research_lab.optimization.eligibility import build_instrument_eligibility
from momentum_research_lab.optimization.returns import ReturnConvention, ReturnObservation
from momentum_research_lab.optimization.risk import (
    PortfolioRiskMetrics,
    RiskCalculationError,
    portfolio_risk_metrics,
)

__all__ = [
    "AlphaEstimate",
    "AllocationWeight",
    "CovarianceConfig",
    "CovarianceDiagnostics",
    "CovarianceEstimate",
    "CovarianceEstimationError",
    "CovarianceFailureCode",
    "CovarianceRegularization",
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
    "InfeasibilityIssue",
    "InfeasibilityReport",
    "InstrumentEligibility",
    "InstrumentTransitionCost",
    "LiquidityCapacity",
    "MissingDataPolicy",
    "PortfolioRiskMetrics",
    "RiskCalculationError",
    "ReturnConvention",
    "ReturnObservation",
    "SampleCovarianceEstimator",
    "PortfolioConstraintEvaluator",
    "TransitionCostEstimate",
    "TurnoverConvention",
    "portfolio_risk_metrics",
    "transition_cost_estimate_from_stage6_terms",
]
