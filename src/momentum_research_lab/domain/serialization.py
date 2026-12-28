"""Canonical, versioned JSON-compatible representation for domain records."""

from __future__ import annotations

import json
import math
from dataclasses import fields, is_dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from momentum_research_lab.domain.primitives import TimestampNs

DOMAIN_SCHEMA_VERSION = 1


def _decimal_text(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("non-finite Decimal values cannot be serialized")
    normalized = value.normalize()
    return format(normalized, "f") if normalized else "0"


def to_primitive(value: Any) -> Any:
    """Convert supported domain values to deterministic JSON-compatible primitives."""
    if isinstance(value, TimestampNs):
        return value.value
    if isinstance(value, Decimal):
        return _decimal_text(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("naive datetime cannot be serialized")
        utc_value = value.astimezone(UTC).isoformat(timespec="microseconds")
        return utc_value.replace("+00:00", "Z")
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite float cannot be serialized")
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: to_primitive(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("canonical mapping keys must be strings")
        return {key: to_primitive(value[key]) for key in sorted(value)}
    if isinstance(value, (tuple, list)):
        return [to_primitive(item) for item in value]
    raise TypeError(f"unsupported domain serialization type: {type(value).__name__}")


def canonical_json_bytes(value: Any) -> bytes:
    """Serialize a domain value using stable UTF-8 JSON without float coercion."""
    try:
        return json.dumps(
            to_primitive(value),
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"domain serialization failed: {exc}") from exc


def canonical_json_text(value: Any) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def versioned_domain_record(value: Any) -> dict[str, Any]:
    """Wrap a dataclass record with an explicit schema version and stable type name."""
    if not is_dataclass(value) or isinstance(value, type):
        raise TypeError("versioned domain records must be dataclass instances")
    return {
        "schema_version": DOMAIN_SCHEMA_VERSION,
        "record_type": type(value).__name__,
        "payload": to_primitive(value),
    }
