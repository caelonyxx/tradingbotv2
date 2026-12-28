"""Infrastructure-facing canonical serialization helpers."""

from __future__ import annotations

from typing import Any

from momentum_research_lab.domain.serialization import canonical_json_bytes as _canonical_json_bytes
from momentum_research_lab.domain.serialization import canonical_json_text as _canonical_json_text
from momentum_research_lab.domain.serialization import to_primitive as _to_primitive
from momentum_research_lab.domain.serialization import versioned_domain_record
from momentum_research_lab.infrastructure.errors import SerializationError


def to_primitive(value: Any) -> Any:
    """Convert a supported domain value to deterministic JSON primitives."""
    try:
        return _to_primitive(value)
    except (TypeError, ValueError) as exc:
        raise SerializationError(
            "unsupported or invalid value for canonical serialization",
            context={"value_type": type(value).__name__, "error": str(exc)},
        ) from exc


def canonical_json_bytes(value: Any) -> bytes:
    """Return canonical UTF-8 JSON bytes."""
    try:
        return _canonical_json_bytes(value)
    except (TypeError, ValueError) as exc:
        raise SerializationError(
            "canonical JSON byte serialization failed",
            context={"value_type": type(value).__name__, "error": str(exc)},
        ) from exc


def canonical_json_text(value: Any) -> str:
    """Return canonical JSON text."""
    try:
        return _canonical_json_text(value)
    except (TypeError, ValueError) as exc:
        raise SerializationError(
            "canonical JSON text serialization failed",
            context={"value_type": type(value).__name__, "error": str(exc)},
        ) from exc


def serialize_domain_record(value: Any) -> dict[str, Any]:
    """Return a versioned canonical record envelope."""
    try:
        return versioned_domain_record(value)
    except (TypeError, ValueError) as exc:
        raise SerializationError(
            "domain record serialization failed",
            context={"value_type": type(value).__name__, "error": str(exc)},
        ) from exc
