"""Exact financial primitives and UTC nanosecond timestamp conversions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_CURRENCY = re.compile(r"^[A-Z]{3,12}$")


def _decimal(value: Decimal | str | int, name: str) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError(f"{name} must not be supplied as float or bool")
    try:
        result = value if isinstance(value, Decimal) else Decimal(value)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"{name} must be a valid decimal") from exc
    if not result.is_finite():
        raise ValueError(f"{name} must be finite")
    return result


@dataclass(frozen=True, slots=True)
class TimestampNs:
    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int) or self.value < 0:
            raise ValueError("TimestampNs must be a nonnegative integer")

    def __int__(self) -> int:
        return self.value


@dataclass(frozen=True, slots=True)
class Currency:
    code: str

    def __post_init__(self) -> None:
        normalized = self.code.upper()
        if not _CURRENCY.fullmatch(normalized):
            raise ValueError("currency must be an uppercase 3-12 character code")
        object.__setattr__(self, "code", normalized)


@dataclass(frozen=True, slots=True)
class Price:
    amount: Decimal

    def __post_init__(self) -> None:
        amount = _decimal(self.amount, "price")
        if amount <= 0:
            raise ValueError("price must be positive")
        object.__setattr__(self, "amount", amount)


@dataclass(frozen=True, slots=True)
class Quantity:
    amount: Decimal

    def __post_init__(self) -> None:
        amount = _decimal(self.amount, "quantity")
        if amount < 0:
            raise ValueError("quantity must be nonnegative")
        object.__setattr__(self, "amount", amount)


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: Currency

    def __post_init__(self) -> None:
        amount = _decimal(self.amount, "money amount")
        object.__setattr__(self, "amount", amount)

    def __add__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise ValueError("cannot add Money values with different currencies")
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: Money) -> Money:
        if self.currency != other.currency:
            raise ValueError("cannot subtract Money values with different currencies")
        return Money(self.amount - other.amount, self.currency)


@dataclass(frozen=True, slots=True)
class PortfolioWeight:
    value: Decimal

    def __post_init__(self) -> None:
        value = _decimal(self.value, "portfolio weight")
        if value < -1 or value > 1:
            raise ValueError("portfolio weight must be between -1 and 1")
        object.__setattr__(self, "value", value)


@dataclass(frozen=True, slots=True)
class BasisPoints:
    value: Decimal

    def __post_init__(self) -> None:
        value = _decimal(self.value, "basis points")
        if value < 0:
            raise ValueError("basis points must be nonnegative")
        object.__setattr__(self, "value", value)

    def as_rate(self) -> Decimal:
        return self.value / Decimal(10_000)


@dataclass(frozen=True, slots=True)
class PriceTicks:
    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int) or self.value < 0:
            raise ValueError("price ticks must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class QuantityLots:
    value: int

    def __post_init__(self) -> None:
        if isinstance(self.value, bool) or not isinstance(self.value, int) or self.value < 0:
            raise ValueError("quantity lots must be a nonnegative integer")


def datetime_to_timestamp_ns(value: datetime) -> TimestampNs:
    """Convert an aware datetime to epoch ns; datetime contributes microsecond precision."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("naive datetime is not permitted")
    utc_value = value.astimezone(UTC)
    delta = utc_value - _EPOCH
    value_ns = (delta.days * 86_400 + delta.seconds) * 1_000_000_000
    value_ns += delta.microseconds * 1_000
    return TimestampNs(value_ns)


def timestamp_ns_to_datetime(value: TimestampNs) -> datetime:
    """Convert epoch ns to UTC datetime, truncating sub-microsecond remainder."""
    microseconds = value.value // 1_000
    return _EPOCH + timedelta(microseconds=microseconds)
