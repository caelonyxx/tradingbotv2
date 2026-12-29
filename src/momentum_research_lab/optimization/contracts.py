"""Typed dimensions and point-in-time provenance validation for optimization inputs."""

from __future__ import annotations

import re
from enum import StrEnum

from momentum_research_lab.domain.primitives import Currency, TimestampNs


class ConstraintUnit(StrEnum):
    """Physical or mathematical dimension associated with a rule threshold."""

    PORTFOLIO_WEIGHT = "PORTFOLIO_WEIGHT"
    CURRENCY_AMOUNT = "CURRENCY_AMOUNT"
    COUNT = "COUNT"


_EXPECTED_UNITS = {
    "INSTRUMENT_WEIGHT": ConstraintUnit.PORTFOLIO_WEIGHT,
    "GROSS_EXPOSURE": ConstraintUnit.PORTFOLIO_WEIGHT,
    "NET_EXPOSURE": ConstraintUnit.PORTFOLIO_WEIGHT,
    "GROUP_EXPOSURE": ConstraintUnit.PORTFOLIO_WEIGHT,
    "TURNOVER": ConstraintUnit.PORTFOLIO_WEIGHT,
    "FULLY_INVESTED": ConstraintUnit.PORTFOLIO_WEIGHT,
    "TRANSACTION_COST": ConstraintUnit.CURRENCY_AMOUNT,
    "INSTRUMENT_TRANSACTION_COST": ConstraintUnit.CURRENCY_AMOUNT,
    "LIQUIDITY": ConstraintUnit.CURRENCY_AMOUNT,
    "CASH_BALANCE": ConstraintUnit.CURRENCY_AMOUNT,
    "CASH_FEASIBILITY": ConstraintUnit.CURRENCY_AMOUNT,
    "MIN_POSITIONS": ConstraintUnit.COUNT,
}


def validate_constraint_dimensions(
    category: str,
    unit: ConstraintUnit | None,
    currency: Currency | None,
) -> None:
    """Reject thresholds whose mathematical dimension or currency is ambiguous."""
    expected_unit = _EXPECTED_UNITS.get(category)
    if expected_unit is None:
        if category != "LONG_ONLY":
            raise ValueError(
                f"unsupported constraint category for dimensional validation: {category}"
            )
        if unit is not None or currency is not None:
            raise ValueError("long-only rule does not accept a threshold unit or currency")
        return

    if unit is not expected_unit:
        raise ValueError(f"{category} requires unit {expected_unit.value}")
    if expected_unit is ConstraintUnit.CURRENCY_AMOUNT and currency is None:
        raise ValueError(f"{category} requires an explicit currency")
    if expected_unit is not ConstraintUnit.CURRENCY_AMOUNT and currency is not None:
        raise ValueError(f"{category} must not specify a currency")


def validate_liquidity_provenance(
    observed_at: TimestampNs,
    available_at: TimestampNs,
    source_revision_id: str,
) -> None:
    """Validate event-time/knowledge-time ordering and immutable source identity."""
    if available_at.value < observed_at.value:
        raise ValueError("liquidity capacity availability cannot precede its observation")
    if re.fullmatch(r"[0-9a-f]{64}", source_revision_id) is None:
        raise ValueError("liquidity source revision ID must be lowercase SHA-256")
