"""Explicit-unit UTC timestamp parsing without floating-point intermediates."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from momentum_research_lab.data.ingestion.records import TimestampUnit
from momentum_research_lab.domain.primitives import TimestampNs

_INT64_MAX = 2**63 - 1
_INTEGER = re.compile(r"^[0-9]+$")
_ISO8601 = re.compile(
    r"^(?P<date>[0-9]{4}-[0-9]{2}-[0-9]{2})[T ]"
    r"(?P<time>[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?P<fraction>\.[0-9]{1,9})?"
    r"(?P<zone>Z|[+-][0-9]{2}:[0-9]{2})$"
)


class TimestampParseError(ValueError):
    """Timestamp parse failure with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _check_range(value_ns: int) -> TimestampNs:
    if value_ns < 0:
        raise TimestampParseError(
            "NEGATIVE_TIMESTAMP", "timestamps before the Unix epoch are unsupported"
        )
    if value_ns > _INT64_MAX:
        raise TimestampParseError(
            "TIMESTAMP_OVERFLOW", "timestamp exceeds signed 64-bit nanosecond range"
        )
    return TimestampNs(value_ns)


def _parse_iso8601(value: str) -> TimestampNs:
    match = _ISO8601.fullmatch(value.strip())
    if match is None:
        raise TimestampParseError(
            "INVALID_TIMESTAMP", "ISO-8601 timestamp requires an explicit UTC offset"
        )
    zone = match.group("zone")
    normalized_zone = "+00:00" if zone == "Z" else zone
    try:
        parsed = datetime.fromisoformat(
            f"{match.group('date')}T{match.group('time')}{normalized_zone}"
        )
    except ValueError as exc:
        raise TimestampParseError("INVALID_TIMESTAMP", str(exc)) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise TimestampParseError(
            "NAIVE_TIMESTAMP", "timezone-naive timestamps are not permitted"
        )
    utc_value = parsed.astimezone(UTC)
    delta = utc_value - datetime(1970, 1, 1, tzinfo=UTC)
    seconds = delta.days * 86_400 + delta.seconds
    fraction_text = (match.group("fraction") or "").lstrip(".")
    fraction_ns = int(fraction_text.ljust(9, "0")) if fraction_text else 0
    return _check_range(seconds * 1_000_000_000 + fraction_ns)


def parse_timestamp(
    value: str | int,
    unit: TimestampUnit,
    *,
    timestamp_format: str | None = None,
) -> TimestampNs:
    """Parse a timestamp using its declared source unit; magnitude is never guessed."""
    if isinstance(value, bool):
        raise TimestampParseError("INVALID_TIMESTAMP", "boolean is not a timestamp")
    if unit is TimestampUnit.ISO8601:
        if not isinstance(value, str):
            raise TimestampParseError(
                "INVALID_TIMESTAMP", "ISO-8601 timestamps must be strings"
            )
        if timestamp_format is not None:
            try:
                parsed = datetime.strptime(value, timestamp_format)
            except ValueError as exc:
                raise TimestampParseError("INVALID_TIMESTAMP", str(exc)) from exc
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise TimestampParseError(
                    "NAIVE_TIMESTAMP", "custom datetime formats must include a timezone"
                )
            utc_value = parsed.astimezone(UTC)
            delta = utc_value - datetime(1970, 1, 1, tzinfo=UTC)
            value_ns = (
                (delta.days * 86_400 + delta.seconds) * 1_000_000_000
                + delta.microseconds * 1_000
            )
            return _check_range(value_ns)
        return _parse_iso8601(value)

    text = str(value).strip()
    if not _INTEGER.fullmatch(text):
        raise TimestampParseError(
            "INVALID_TIMESTAMP", "numeric timestamp must be an unsigned integer string"
        )
    raw_value = int(text)
    multipliers = {
        TimestampUnit.UNIX_SECONDS: 1_000_000_000,
        TimestampUnit.UNIX_MILLISECONDS: 1_000_000,
        TimestampUnit.UNIX_MICROSECONDS: 1_000,
        TimestampUnit.UNIX_NANOSECONDS: 1,
    }
    try:
        multiplier = multipliers[unit]
    except KeyError as exc:
        raise TimestampParseError(
            "UNSUPPORTED_TIMESTAMP_UNIT", f"unsupported timestamp unit: {unit}"
        ) from exc
    return _check_range(raw_value * multiplier)
