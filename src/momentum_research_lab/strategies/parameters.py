"""Strategy parameter schema shared with the feature registry."""

from momentum_research_lab.features.parameters import (
    FeatureParameterSchema,
    ParameterConstraint,
    ParameterField,
    ParameterRelation,
    ParameterType,
)

StrategyParameterSchema = FeatureParameterSchema

__all__ = [
    "ParameterConstraint",
    "ParameterField",
    "ParameterRelation",
    "ParameterType",
    "StrategyParameterSchema",
]
