from decimal import Decimal

import pytest

from momentum_research_lab.data.ingestion.numeric_parser import (
    NumericParseError,
    parse_decimal,
    parse_nonnegative_integer,
)


def test_decimal_parser_preserves_exact_decimal_value() -> None:
    value = parse_decimal("123456789.123456789")
    assert value == Decimal("123456789.123456789")
    assert value.as_tuple().exponent == -9


def test_thousands_separator_requires_explicit_configuration() -> None:
    with pytest.raises(NumericParseError):
        parse_decimal("1,234.50")
    assert parse_decimal("1,234.50", thousands_separator=",") == Decimal("1234.50")
    with pytest.raises(NumericParseError):
        parse_decimal("1,23.50", thousands_separator=",")


@pytest.mark.parametrize("value", ["", "NaN", "Infinity", "-Infinity", "abc"])
def test_invalid_or_non_finite_decimal_is_rejected(value: str) -> None:
    with pytest.raises(NumericParseError):
        parse_decimal(value)


def test_binary_float_and_boolean_are_rejected() -> None:
    with pytest.raises(NumericParseError):
        parse_decimal(0.1)  # type: ignore[arg-type]
    with pytest.raises(NumericParseError):
        parse_decimal(True)  # type: ignore[arg-type]


def test_scientific_notation_and_excess_precision_follow_profile() -> None:
    with pytest.raises(NumericParseError):
        parse_decimal("1e-8", allow_scientific_notation=False)
    with pytest.raises(NumericParseError, match="decimal places"):
        parse_decimal("1.234", max_decimal_places=2)
    assert parse_decimal("1.20", max_decimal_places=2) == Decimal("1.20")


def test_trade_count_requires_nonnegative_integer_text() -> None:
    assert parse_nonnegative_integer("123") == 123
    with pytest.raises(NumericParseError):
        parse_nonnegative_integer("-1")
    with pytest.raises(NumericParseError):
        parse_nonnegative_integer("1.0")
