"""Shared typed contract and input semantics for stateful computation."""

from __future__ import annotations

import math
from numbers import Real
from typing import Any, Self

from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)
from momentum_research_lab.domain.primitives import TimestampNs


def normalize_timestamp(value: int | TimestampNs | None) -> int | None:
    if value is None:
        return None
    result = value.value if isinstance(value, TimestampNs) else value
    if isinstance(result, bool) or not isinstance(result, int) or result < 0:
        raise ValueError("timestamp_ns must be a nonnegative integer or TimestampNs")
    return result


class BaseOperator:
    """Base contract; subclasses implement deterministic state and snapshot hooks."""

    operator_type = "base"
    operator_version = "1.0.0"

    def __init__(self, invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT) -> None:
        self.invalid_policy = InvalidInputPolicy(invalid_policy)
        self.last_timestamp_ns: int | None = None
        self.accepted_count = 0
        self.invalid_input_count = 0
        self.last_status = OperatorStatus.EMPTY

    def reset(self) -> None:
        self.last_timestamp_ns = None
        self.accepted_count = 0
        self.invalid_input_count = 0
        self.last_status = OperatorStatus.EMPTY
        self._reset_state()

    def _reset_state(self) -> None:
        pass

    def _check_timestamp(self, timestamp_ns: int | TimestampNs | None) -> int | None:
        timestamp = normalize_timestamp(timestamp_ns)
        if (
            timestamp is not None
            and self.last_timestamp_ns is not None
            and timestamp < self.last_timestamp_ns
        ):
            raise ValueError("operator timestamps must be nondecreasing")
        return timestamp

    def _prepare(
        self, value: float | int | None, timestamp_ns: int | TimestampNs | None
    ) -> float | None:
        timestamp = self._check_timestamp(timestamp_ns)
        invalid = value is None or isinstance(value, bool) or not isinstance(value, Real)
        numeric = None if invalid else float(value)
        invalid = invalid or numeric is None or not math.isfinite(numeric)
        if invalid:
            if self.invalid_policy is InvalidInputPolicy.REJECT:
                raise ValueError("observation must be a finite numeric value")
            self.invalid_input_count += 1
            if self.invalid_policy is InvalidInputPolicy.RESET_ON_GAP:
                self.reset()
                self.invalid_input_count = 1
            if timestamp is not None:
                self.last_timestamp_ns = timestamp
            self.last_status = OperatorStatus.INVALID_INPUT
            return None
        if timestamp is not None:
            self.last_timestamp_ns = timestamp
        self.accepted_count += 1
        return numeric

    def _prepare_pair(
        self,
        x: float | int | None,
        y: float | int | None,
        timestamp_ns: int | TimestampNs | None,
    ) -> tuple[float, float] | None:
        timestamp = self._check_timestamp(timestamp_ns)
        values = (x, y)
        invalid = any(
            value is None
            or isinstance(value, bool)
            or not isinstance(value, Real)
            or not math.isfinite(float(value))
            for value in values
        )
        if invalid:
            if self.invalid_policy is InvalidInputPolicy.REJECT:
                raise ValueError("both paired observations must be finite numeric values")
            self.invalid_input_count += 1
            if self.invalid_policy is InvalidInputPolicy.RESET_ON_GAP:
                self.reset()
                self.invalid_input_count = 1
            if timestamp is not None:
                self.last_timestamp_ns = timestamp
            self.last_status = OperatorStatus.INVALID_INPUT
            return None
        if timestamp is not None:
            self.last_timestamp_ns = timestamp
        assert x is not None and y is not None
        self.accepted_count += 1
        return float(x), float(y)

    def _base_state(self) -> dict[str, Any]:
        return {
            "accepted_count": self.accepted_count,
            "invalid_input_count": self.invalid_input_count,
            "last_timestamp_ns": self.last_timestamp_ns,
            "last_status": self.last_status.value,
        }

    def _restore_base_state(self, state: dict[str, Any]) -> None:
        accepted = state["accepted_count"]
        invalid = state["invalid_input_count"]
        timestamp = state["last_timestamp_ns"]
        if (
            isinstance(accepted, bool)
            or not isinstance(accepted, int)
            or accepted < 0
            or isinstance(invalid, bool)
            or not isinstance(invalid, int)
            or invalid < 0
        ):
            raise ValueError("invalid operator counters in snapshot")
        self.accepted_count = accepted
        self.invalid_input_count = invalid
        self.last_timestamp_ns = normalize_timestamp(timestamp)
        self.last_status = OperatorStatus(state["last_status"])

    def _snapshot(self, parameters: dict[str, Any], state: dict[str, Any]) -> Any:
        from momentum_research_lab.computation.snapshots.operator_snapshot import (
            OperatorSnapshot,
        )

        return OperatorSnapshot.create(
            self.operator_type, self.operator_version, parameters, state
        )

    def snapshot(self) -> Any:
        raise NotImplementedError

    def _restore_state(self, state: dict[str, Any]) -> None:
        raise NotImplementedError

    @classmethod
    def from_snapshot(cls: type[Self], snapshot: Any) -> Self:
        if snapshot.operator_type != cls.operator_type:
            raise ValueError("operator snapshot type mismatch")
        if snapshot.operator_version != cls.operator_version:
            raise ValueError("unsupported operator implementation version")
        instance = cls(**dict(snapshot.parameters))
        instance._restore_state(dict(snapshot.state))
        return instance

    def current(self) -> OperatorResult:
        raise NotImplementedError

    def _result(
        self,
        value: float | tuple[float, float] | None,
        status: OperatorStatus,
        window_size: int | None = None,
        warmup_required: int = 1,
    ) -> OperatorResult:
        self.last_status = status
        return OperatorResult(
            value=value,
            status=status,
            accepted_count=self.accepted_count,
            window_size=window_size,
            warmup_required=warmup_required,
            timestamp_ns=self.last_timestamp_ns,
        )
