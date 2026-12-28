"""Exact Decimal parsing for financial source fields."""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation


class NumericParseError(ValueError):
    """Numeric parse failure with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def parse_decimal(
    value: str | int | Decimal,
    *,
    thousands_separator: str | None = None,
    allow_scientific_notation: bool = True,
    max_decimal_places: int | None = None,
) -> Decimal:
    """Parse exact decimal text without binary-float conversion or rounding."""
    if isinstance(value, bool) or isinstance(value, float):
        raise NumericParseError(
            "INVALID_NUMERIC", "boolean and binary-float values are not accepted"
        )
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    else:
        original = value.strip()
        if not original:
            raise NumericParseError("MISSING_NUMERIC", "numeric field is empty")
        if thousands_separator is not None:
            if len(thousands_separator) != 1 or thousands_separator in "+-.eE0123456789":
                raise ValueError("thousands_separator must be one unambiguous character")
            pattern = (
                rf"^[+-]?(?:[0-9]{{1,3}}"
                rf"(?:{re.escape(thousands_separator)}[0-9]{{3}})+|[0-9]+)"
                rf"(?:\.[0-9]+)?$"
            )
            if not re.fullmatch(pattern, original):
                raise NumericParseError(
                    "INVALID_NUMERIC", "numeric value has invalid thousands grouping"
                )
            original = original.replace(thousands_separator, "")
        elif "," in original:
            raise NumericParseError("INVALID_NUMERIC", "thousands separator is not configured")
        if not allow_scientific_notation and ("e" in original.lower()):
            raise NumericParseError(
                "SCIENTIFIC_NOTATION_NOT_ALLOWED",
                "scientific notation is prohibited by this source profile",
            )
        try:
            result = Decimal(original)
        except (InvalidOperation, ValueError) as exc:
            raise NumericParseError("INVALID_NUMERIC", "value is not a decimal") from exc
    if not result.is_finite():
        raise NumericParseError("NON_FINITE_NUMERIC", "NaN and infinity are not accepted")
    if max_decimal_places is not None:
        if max_decimal_places < 0:
            raise ValueError("max_decimal_places must be nonnegative")
        exponent = result.as_tuple().exponent
        if not isinstance(exponent, int):
            raise NumericParseError(
                "NON_FINITE_NUMERIC", "numeric exponent is not finite"
            )
        scale = max(0, -exponent)
        if scale > max_decimal_places:
            raise NumericParseError(
                "EXCESS_PRECISION",
                f"numeric value has {scale} decimal places; limit is {max_decimal_places}",
            )
    return result


def parse_integer(value: str | int) -> int:
    """Parse integer text; semantic sign/range checks belong to data quality."""
    if isinstance(value, bool):
        raise NumericParseError("INVALID_INTEGER", "boolean is not an integer field")
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        raise NumericParseError(
            "INVALID_INTEGER", "integer field must contain signed decimal digits"
        )
    return int(text)
