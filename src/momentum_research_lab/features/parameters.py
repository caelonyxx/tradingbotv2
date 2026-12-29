"""Typed feature parameter validation and canonical SHA-256 identity."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from hashlib import sha256
from typing import Any

from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class ParameterType(StrEnum):
    INTEGER = "INTEGER"
    NUMBER = "NUMBER"
    BOOLEAN = "BOOLEAN"
    STRING = "STRING"


@dataclass(frozen=True, slots=True)
class ParameterField:
    name: str
    value_type: ParameterType
    default: int | float | bool | str | Decimal
    minimum: int | float | Decimal | None = None
    maximum: int | float | Decimal | None = None
    allowed_values: tuple[int | float | bool | str | Decimal, ...] = ()

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("parameter name must be nonempty")
        for bound in (self.minimum, self.maximum):
            if isinstance(bound, float) and (bound != bound or abs(bound) == float("inf")):
                raise ValueError("parameter bounds must be finite")
            if isinstance(bound, Decimal) and not bound.is_finite():
                raise ValueError("parameter bounds must be finite")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("parameter minimum must not exceed maximum")


class ParameterRelation(StrEnum):
    LESS_THAN = "LESS_THAN"
    LESS_THAN_OR_EQUAL = "LESS_THAN_OR_EQUAL"
    GREATER_THAN = "GREATER_THAN"
    GREATER_THAN_OR_EQUAL = "GREATER_THAN_OR_EQUAL"
    NOT_EQUAL = "NOT_EQUAL"


@dataclass(frozen=True, slots=True)
class ParameterConstraint:
    left: str
    relation: ParameterRelation
    right: str | int | float | Decimal

    def __post_init__(self) -> None:
        if not self.left.strip():
            raise ValueError("constraint left parameter must be nonempty")


@dataclass(frozen=True, slots=True)
class FeatureParameterSchema:
    fields: tuple[ParameterField, ...] = ()
    constraints: tuple[ParameterConstraint, ...] = ()

    def __post_init__(self) -> None:
        names = [item.name for item in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("parameter field names must be unique")

    def validate(self, supplied: dict[str, Any] | None = None) -> dict[str, Any]:
        values = dict(supplied or {})
        definitions = {item.name: item for item in self.fields}
        unknown = set(values) - set(definitions)
        if unknown:
            raise ValueError(f"unknown feature parameters: {sorted(unknown)}")
        result: dict[str, Any] = {}
        for field in self.fields:
            value = values.get(field.name, field.default)
            if field.value_type is ParameterType.INTEGER:
                valid = isinstance(value, int) and not isinstance(value, bool)
            elif field.value_type is ParameterType.NUMBER:
                valid = isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
            elif field.value_type is ParameterType.BOOLEAN:
                valid = isinstance(value, bool)
            else:
                valid = isinstance(value, str)
            if not valid:
                raise ValueError(f"parameter {field.name} has an invalid type")
            if isinstance(value, float) and (value != value or abs(value) == float("inf")):
                raise ValueError(f"parameter {field.name} must be finite")
            if isinstance(value, Decimal) and not value.is_finite():
                raise ValueError(f"parameter {field.name} must be finite")
            if field.minimum is not None and value < field.minimum:
                raise ValueError(f"parameter {field.name} is below its minimum")
            if field.maximum is not None and value > field.maximum:
                raise ValueError(f"parameter {field.name} is above its maximum")
            if field.allowed_values and value not in field.allowed_values:
                raise ValueError(f"parameter {field.name} is not an allowed value")
            result[field.name] = value
        for constraint in self.constraints:
            if constraint.left not in result:
                raise ValueError(f"constraint references unknown parameter: {constraint.left}")
            left = result[constraint.left]
            right = (
                result.get(constraint.right, constraint.right)
                if isinstance(constraint.right, str)
                else constraint.right
            )
            if constraint.relation is ParameterRelation.LESS_THAN:
                valid = left < right
            elif constraint.relation is ParameterRelation.LESS_THAN_OR_EQUAL:
                valid = left <= right
            elif constraint.relation is ParameterRelation.GREATER_THAN:
                valid = left > right
            elif constraint.relation is ParameterRelation.GREATER_THAN_OR_EQUAL:
                valid = left >= right
            else:
                valid = left != right
            if not valid:
                raise ValueError(
                    "cross-parameter constraint failed: "
                    f"{constraint.left} {constraint.relation.value} {constraint.right}"
                )
        return result

    def parameter_hash(self, supplied: dict[str, Any] | None = None) -> str:
        values = self.validate(supplied)
        return sha256(canonical_json_bytes(values)).hexdigest()
