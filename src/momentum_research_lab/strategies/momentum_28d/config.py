"""Typed configuration adapter for the reference momentum strategy."""

from decimal import Decimal

from momentum_research_lab.config.models import MomentumStrategyConfig
from momentum_research_lab.features.parameters import (
    FeatureParameterSchema,
    ParameterField,
    ParameterType,
)

MOMENTUM_28D_PARAMETER_SCHEMA = FeatureParameterSchema(
    (
        ParameterField("lookback_period", ParameterType.INTEGER, 28, minimum=28, maximum=28),
        ParameterField(
            "long_threshold",
            ParameterType.NUMBER,
            Decimal("0"),
            minimum=Decimal("0"),
            maximum=Decimal("0"),
        ),
        ParameterField("decision_interval", ParameterType.STRING, "1d", allowed_values=("1d",)),
        ParameterField(
            "missing_data_policy",
            ParameterType.STRING,
            "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS",
            allowed_values=("REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS",),
        ),
    )
)


def strategy_parameters_from_config(
    config: MomentumStrategyConfig,
) -> dict[str, object]:
    """Translate the single authoritative typed app config into registry parameters."""
    if config.strategy_id != "momentum_28d" or config.strategy_version != "1.0.0":
        raise ValueError("reference momentum strategy identity/version is fixed at 1.0.0")
    return {
        "lookback_period": config.lookback_period,
        "long_threshold": config.long_threshold,
        "decision_interval": config.decision_interval,
        "missing_data_policy": config.missing_data_policy,
    }
