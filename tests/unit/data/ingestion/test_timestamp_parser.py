import pytest

from momentum_research_lab.data.ingestion.records import TimestampUnit
from momentum_research_lab.data.ingestion.timestamp_parser import (
    TimestampParseError,
    parse_timestamp,
)

EPOCH_2024_NS = 1_704_067_200_000_000_000


@pytest.mark.parametrize(
    ("value", "unit"),
    [
        ("1704067200", TimestampUnit.UNIX_SECONDS),
        ("1704067200000", TimestampUnit.UNIX_MILLISECONDS),
        ("1704067200000000", TimestampUnit.UNIX_MICROSECONDS),
        ("1704067200000000000", TimestampUnit.UNIX_NANOSECONDS),
    ],
)
def test_explicit_numeric_timestamp_units(value: str, unit: TimestampUnit) -> None:
    assert parse_timestamp(value, unit).value == EPOCH_2024_NS


def test_iso8601_preserves_nine_digit_fractional_precision() -> None:
    parsed = parse_timestamp(
        "2024-01-01T00:00:00.123456789Z", TimestampUnit.ISO8601
    )
    assert parsed.value == EPOCH_2024_NS + 123_456_789


def test_iso8601_normalizes_explicit_offset_to_utc() -> None:
    parsed = parse_timestamp(
        "2024-01-01T08:00:00.123456789+08:00", TimestampUnit.ISO8601
    )
    assert parsed.value == EPOCH_2024_NS + 123_456_789


def test_custom_datetime_format_requires_timezone() -> None:
    parsed = parse_timestamp(
        "2024-01-01 00:00:00+0000",
        TimestampUnit.ISO8601,
        timestamp_format="%Y-%m-%d %H:%M:%S%z",
    )
    assert parsed.value == EPOCH_2024_NS
    with pytest.raises(TimestampParseError):
        parse_timestamp(
            "2024-01-01 00:00:00",
            TimestampUnit.ISO8601,
            timestamp_format="%Y-%m-%d %H:%M:%S",
        )


def test_numeric_timestamp_is_never_magnitude_guessed() -> None:
    with pytest.raises(TimestampParseError):
        parse_timestamp("1704067200", TimestampUnit.ISO8601)


def test_naive_iso_timestamp_is_rejected() -> None:
    with pytest.raises(TimestampParseError, match="explicit UTC offset"):
        parse_timestamp("2024-01-01T00:00:00", TimestampUnit.ISO8601)


@pytest.mark.parametrize(
    "value",
    ["9223372036854775808", "9223372037"],
)
def test_timestamp_overflow_is_rejected(value: str) -> None:
    unit = (
        TimestampUnit.UNIX_NANOSECONDS
        if len(value) > 12
        else TimestampUnit.UNIX_SECONDS
    )
    with pytest.raises(TimestampParseError, match="signed 64-bit"):
        parse_timestamp(value, unit)


def test_pre_epoch_timestamp_is_rejected() -> None:
    with pytest.raises(TimestampParseError):
        parse_timestamp("-1", TimestampUnit.UNIX_SECONDS)



def test_default_registry_exposes_seconds_and_nanoseconds_profiles() -> None:
    from momentum_research_lab.data.ingestion.format_registry import (
        build_default_registry,
    )

    names = build_default_registry().names
    assert "headered_ohlcv_unix_s" in names
    assert "headered_ohlcv_unix_ns" in names
