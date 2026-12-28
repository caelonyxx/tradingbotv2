"""Named, explicit CSV source profiles and format registry."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from momentum_research_lab.data.ingestion.records import (
    CloseTimeConvention,
    TimestampRole,
    TimestampUnit,
)
from momentum_research_lab.domain.enums import MarketDataInterval

HEADER_ALIASES: Mapping[str, frozenset[str]] = {
    "timestamp": frozenset({"date", "timestamp", "time", "datetime", "open time", "opentime"}),
    "open": frozenset({"open"}),
    "high": frozenset({"high"}),
    "low": frozenset({"low"}),
    "close": frozenset({"close", "adj close", "adjclose", "closing price"}),
    "base_volume": frozenset({"volume", "vol", "base volume", "base asset volume"}),
    "quote_volume": frozenset({"quote volume", "quote asset volume"}),
    "trade_count": frozenset({"number of trades", "trades", "trade count"}),
    "close_time": frozenset({"close time", "closetime"}),
    "taker_buy_base_volume": frozenset({"taker buy base volume", "taker buy base asset volume"}),
    "taker_buy_quote_volume": frozenset({"taker buy quote volume", "taker buy quote asset volume"}),
    "ignore": frozenset({"ignore"}),
}

REQUIRED_HEADER_FIELDS = frozenset({"timestamp", "open", "high", "low", "close", "base_volume"})

BINANCE_SPOT_KLINE_FIELDS = (
    "open_time",
    "open",
    "high",
    "low",
    "close",
    "base_volume",
    "close_time",
    "quote_volume",
    "trade_count",
    "taker_buy_base_volume",
    "taker_buy_quote_volume",
    "ignore",
)


def normalize_header(value: str) -> str:
    """Normalize header punctuation, BOM, case and repeated whitespace."""
    normalized = value.replace("\ufeff", "").strip().lower()
    normalized = re.sub(r"[_-]+", " ", normalized)
    return " ".join(normalized.split())


@dataclass(frozen=True, slots=True)
class CSVFormatProfile:
    """Declared interpretation rules for one source file layout."""

    name: str
    has_header: bool
    timestamp_unit: TimestampUnit
    timestamp_role: TimestampRole
    interval: MarketDataInterval
    close_time_convention: CloseTimeConvention = CloseTimeConvention.UNSPECIFIED
    delimiter: str = ","
    encoding: str = "utf-8-sig"
    positional_fields: tuple[str, ...] = ()
    expected_field_count: int | None = None
    timestamp_format: str | None = None
    thousands_separator: str | None = None
    allow_scientific_notation: bool = True
    max_decimal_places: int | None = None
    ignored_field_names: tuple[str, ...] = ("ignore",)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("profile name must be nonempty")
        if len(self.delimiter) != 1:
            raise ValueError("CSV delimiter must be exactly one character")
        if not self.encoding:
            raise ValueError("CSV encoding must be explicit")
        if not self.has_header and not self.positional_fields:
            raise ValueError("headerless profiles require positional_fields")
        if self.expected_field_count is not None and self.expected_field_count < 1:
            raise ValueError("expected_field_count must be positive")
        if self.positional_fields and len(set(self.positional_fields)) != len(
            self.positional_fields
        ):
            raise ValueError("positional field names must be unique")
        if (
            self.expected_field_count is not None
            and self.positional_fields
            and self.expected_field_count != len(self.positional_fields)
        ):
            raise ValueError("expected_field_count must match positional_fields")
        if self.max_decimal_places is not None and self.max_decimal_places < 0:
            raise ValueError("max_decimal_places must be nonnegative")
        if self.thousands_separator is not None and (
            len(self.thousands_separator) != 1 or self.thousands_separator in "+-.eE0123456789"
        ):
            raise ValueError("thousands_separator must be one unambiguous character")


class FormatRegistry:
    """Explicit registry; conflicting profile names are rejected."""

    def __init__(self, profiles: tuple[CSVFormatProfile, ...] = ()) -> None:
        self._profiles: dict[str, CSVFormatProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(self, profile: CSVFormatProfile) -> None:
        if profile.name in self._profiles:
            raise ValueError(f"format profile already registered: {profile.name}")
        self._profiles[profile.name] = profile

    def get(self, name: str) -> CSVFormatProfile:
        try:
            return self._profiles[name]
        except KeyError as exc:
            raise ValueError(f"unknown CSV format profile: {name}") from exc

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._profiles))


def build_default_registry() -> FormatRegistry:
    """Build the initial explicit generic and Binance positional profiles."""
    return FormatRegistry(
        (
            CSVFormatProfile(
                name="headered_ohlcv_iso8601",
                has_header=True,
                timestamp_unit=TimestampUnit.ISO8601,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
            ),
            CSVFormatProfile(
                name="headered_ohlcv_unix_s",
                has_header=True,
                timestamp_unit=TimestampUnit.UNIX_SECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
            ),
            CSVFormatProfile(
                name="headered_ohlcv_unix_ms",
                has_header=True,
                timestamp_unit=TimestampUnit.UNIX_MILLISECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
            ),
            CSVFormatProfile(
                name="headered_ohlcv_unix_us",
                has_header=True,
                timestamp_unit=TimestampUnit.UNIX_MICROSECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
            ),
            CSVFormatProfile(
                name="headered_ohlcv_unix_ns",
                has_header=True,
                timestamp_unit=TimestampUnit.UNIX_NANOSECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                interval=MarketDataInterval.ONE_DAY,
            ),
            CSVFormatProfile(
                name="binance_spot_kline_ms",
                has_header=False,
                timestamp_unit=TimestampUnit.UNIX_MILLISECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                positional_fields=BINANCE_SPOT_KLINE_FIELDS,
                expected_field_count=12,
                interval=MarketDataInterval.ONE_DAY,
                close_time_convention=CloseTimeConvention.INCLUSIVE,
            ),
            CSVFormatProfile(
                name="binance_spot_kline_us",
                has_header=False,
                timestamp_unit=TimestampUnit.UNIX_MICROSECONDS,
                timestamp_role=TimestampRole.BAR_OPEN,
                positional_fields=BINANCE_SPOT_KLINE_FIELDS,
                expected_field_count=12,
                interval=MarketDataInterval.ONE_DAY,
                close_time_convention=CloseTimeConvention.INCLUSIVE,
            ),
        )
    )
