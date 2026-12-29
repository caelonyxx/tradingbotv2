"""Versioned, hash-verified operator snapshots without arbitrary object serialization."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True, slots=True)
class OperatorSnapshot:
    schema_version: int
    operator_type: str
    operator_version: str
    parameters: dict[str, Any]
    state: dict[str, Any]
    parameter_sha256: str
    state_sha256: str

    @classmethod
    def create(
        cls,
        operator_type: str,
        operator_version: str,
        parameters: dict[str, Any],
        state: dict[str, Any],
    ) -> OperatorSnapshot:
        parameter_bytes = canonical_json_bytes(parameters)
        state_bytes = canonical_json_bytes(state)
        return cls(
            schema_version=1,
            operator_type=operator_type,
            operator_version=operator_version,
            parameters=json.loads(parameter_bytes),
            state=json.loads(state_bytes),
            parameter_sha256=hashlib.sha256(parameter_bytes).hexdigest(),
            state_sha256=hashlib.sha256(state_bytes).hexdigest(),
        )

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported operator snapshot schema")
        if not self.operator_type or not self.operator_version:
            raise ValueError("operator type and version are required")
        parameter_bytes = canonical_json_bytes(self.parameters)
        state_bytes = canonical_json_bytes(self.state)
        if (
            not _SHA256.fullmatch(self.parameter_sha256)
            or hashlib.sha256(parameter_bytes).hexdigest() != self.parameter_sha256
        ):
            raise ValueError("operator parameter hash mismatch")
        if (
            not _SHA256.fullmatch(self.state_sha256)
            or hashlib.sha256(state_bytes).hexdigest() != self.state_sha256
        ):
            raise ValueError("operator state hash mismatch")

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(
            {
                "schema_version": self.schema_version,
                "operator_type": self.operator_type,
                "operator_version": self.operator_version,
                "parameters": self.parameters,
                "state": self.state,
                "parameter_sha256": self.parameter_sha256,
                "state_sha256": self.state_sha256,
            }
        )

    @classmethod
    def from_bytes(cls, content: bytes) -> OperatorSnapshot:
        try:
            value = json.loads(content)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("invalid operator snapshot JSON") from exc
        if not isinstance(value, dict):
            raise ValueError("operator snapshot must be a JSON object")
        if not isinstance(value.get("parameters"), dict) or not isinstance(
            value.get("state"), dict
        ):
            raise ValueError("operator snapshot parameters and state must be objects")
        return cls(
            schema_version=value["schema_version"],
            operator_type=value["operator_type"],
            operator_version=value["operator_version"],
            parameters=value["parameters"],
            state=value["state"],
            parameter_sha256=value["parameter_sha256"],
            state_sha256=value["state_sha256"],
        )
