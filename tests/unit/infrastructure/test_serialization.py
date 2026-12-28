from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.errors import SerializationError
from momentum_research_lab.infrastructure.serialization import (
    canonical_json_bytes,
    canonical_json_text,
    serialize_domain_record,
    to_primitive,
)


@dataclass(frozen=True)
class ExampleRecord:
    timestamp: TimestampNs
    amount: Decimal


def test_canonical_serialization_preserves_decimal_and_nanoseconds() -> None:
    value = ExampleRecord(TimestampNs(123456789), Decimal("1.2300"))
    text = canonical_json_text(value)
    assert '"timestamp":123456789' in text
    assert '"amount":"1.23"' in text
    assert canonical_json_bytes(value) == text.encode("utf-8")
    assert to_primitive(datetime(1970, 1, 1, tzinfo=UTC)) == "1970-01-01T00:00:00.000000Z"


def test_serialization_rejects_non_finite_and_unsupported_values() -> None:
    with pytest.raises(SerializationError):
        canonical_json_text(float("nan"))
    with pytest.raises(SerializationError):
        canonical_json_text(object())


def test_versioned_domain_record_is_explicit() -> None:
    record = serialize_domain_record(ExampleRecord(TimestampNs(5), Decimal("2")))
    assert record["schema_version"] == 1
    assert record["record_type"] == "ExampleRecord"
