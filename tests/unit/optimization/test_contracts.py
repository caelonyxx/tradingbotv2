"""Focused tests for dimensional and point-in-time provenance contracts."""

from __future__ import annotations

from enum import StrEnum

import pytest

from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.optimization.contracts import (
    ConstraintUnit,
    validate_constraint_dimensions,
    validate_liquidity_provenance,
)

USDT = Currency("USDT")


@pytest.mark.parametrize(
    ("category", "unit", "currency"),
    [
        ("INSTRUMENT_WEIGHT", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("GROSS_EXPOSURE", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("NET_EXPOSURE", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("GROUP_EXPOSURE", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("TURNOVER", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("FULLY_INVESTED", ConstraintUnit.PORTFOLIO_WEIGHT, None),
        ("TRANSACTION_COST", ConstraintUnit.CURRENCY_AMOUNT, USDT),
        ("INSTRUMENT_TRANSACTION_COST", ConstraintUnit.CURRENCY_AMOUNT, USDT),
        ("LIQUIDITY", ConstraintUnit.CURRENCY_AMOUNT, USDT),
        ("CASH_BALANCE", ConstraintUnit.CURRENCY_AMOUNT, USDT),
        ("CASH_FEASIBILITY", ConstraintUnit.CURRENCY_AMOUNT, USDT),
        ("MIN_POSITIONS", ConstraintUnit.COUNT, None),
    ],
)
def test_every_constraint_category_has_an_explicit_valid_dimension(
    category: str,
    unit: ConstraintUnit,
    currency: Currency | None,
) -> None:
    validate_constraint_dimensions(category, unit, currency)


def test_long_only_has_no_numeric_threshold_dimension() -> None:
    validate_constraint_dimensions("LONG_ONLY", None, None)


def test_unknown_constraint_category_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported constraint category"):
        validate_constraint_dimensions("UNKNOWN", None, None)


def test_long_only_rejects_threshold_dimensions() -> None:
    with pytest.raises(ValueError, match="long-only rule"):
        validate_constraint_dimensions("LONG_ONLY", ConstraintUnit.COUNT, None)


def test_constraint_rejects_wrong_dimension() -> None:
    with pytest.raises(ValueError, match="requires unit PORTFOLIO_WEIGHT"):
        validate_constraint_dimensions("GROSS_EXPOSURE", ConstraintUnit.COUNT, None)


def test_monetary_constraint_requires_currency() -> None:
    with pytest.raises(ValueError, match="requires an explicit currency"):
        validate_constraint_dimensions("CASH_BALANCE", ConstraintUnit.CURRENCY_AMOUNT, None)


def test_dimensionless_constraint_rejects_currency() -> None:
    with pytest.raises(ValueError, match="must not specify a currency"):
        validate_constraint_dimensions("MIN_POSITIONS", ConstraintUnit.COUNT, USDT)


def test_liquidity_provenance_accepts_ordered_timestamps_and_sha256_revision() -> None:
    validate_liquidity_provenance(
        TimestampNs(100),
        TimestampNs(100),
        "a" * 64,
    )


def test_liquidity_availability_cannot_precede_observation() -> None:
    with pytest.raises(ValueError, match="cannot precede its observation"):
        validate_liquidity_provenance(
            TimestampNs(101),
            TimestampNs(100),
            "a" * 64,
        )


@pytest.mark.parametrize("revision_id", ["", "A" * 64, "g" * 64, "a" * 63])
def test_liquidity_revision_must_be_lowercase_sha256(revision_id: str) -> None:
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        validate_liquidity_provenance(
            TimestampNs(100),
            TimestampNs(100),
            revision_id,
        )
