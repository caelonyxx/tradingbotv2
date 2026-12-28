"""Exponential moving average with explicit, snapshot-stable seeding."""

from __future__ import annotations

import math
from enum import StrEnum
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)


class EmaSeedPolicy(StrEnum):
    FIRST_VALID = "FIRST_VALID"
    INITIAL_SMA = "INITIAL_SMA"


class ExponentialMovingAverage(BaseOperator):
    operator_type = "ema"

    def __init__(
        self,
        alpha: float,
        seed_policy: EmaSeedPolicy = EmaSeedPolicy.FIRST_VALID,
        seed_period: int | None = None,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not 0 < alpha <= 1:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = float(alpha)
        self.seed_policy = EmaSeedPolicy(seed_policy)
        if self.seed_policy is EmaSeedPolicy.INITIAL_SMA:
            if (
                isinstance(seed_period, bool)
                or not isinstance(seed_period, int)
                or seed_period <= 0
            ):
                raise ValueError("INITIAL_SMA requires a positive seed_period")
        elif seed_period not in (None, 1):
            raise ValueError("FIRST_VALID uses seed_period=None or 1")
        self.seed_period = 1 if seed_period is None else seed_period
        self._seed_values: list[float] = []
        self._value: float | None = None

    @classmethod
    def from_span(
        cls,
        span: int,
        seed_policy: EmaSeedPolicy = EmaSeedPolicy.FIRST_VALID,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> ExponentialMovingAverage:
        if isinstance(span, bool) or not isinstance(span, int) or span <= 0:
            raise ValueError("span must be a positive integer")
        seed_period = span if seed_policy is EmaSeedPolicy.INITIAL_SMA else None
        return cls(2.0 / (span + 1.0), seed_policy, seed_period, invalid_policy)

    def _reset_state(self) -> None:
        self._seed_values.clear()
        self._value = None

    def update(
        self, value: float | int | None, timestamp_ns: int | None = None
    ) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.seed_period, self.seed_period
            )
        if self._value is None:
            if self.seed_policy is EmaSeedPolicy.FIRST_VALID:
                self._value = observation
            else:
                self._seed_values.append(observation)
                if len(self._seed_values) == self.seed_period:
                    self._value = math.fsum(self._seed_values) / self.seed_period
        else:
            self._value = self.alpha * observation + (1.0 - self.alpha) * self._value
        return self.current()

    def current(self) -> OperatorResult:
        if self._value is None:
            status = OperatorStatus.EMPTY if self.accepted_count == 0 else OperatorStatus.WARMING_UP
            return self._result(None, status, None, self.seed_period)
        if not math.isfinite(self._value):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        return self._result(self._value, OperatorStatus.VALID, self.seed_period, self.seed_period)

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {
                "alpha": self.alpha,
                "seed_policy": self.seed_policy.value,
                "seed_period": self.seed_period,
                "invalid_policy": self.invalid_policy.value,
            },
            {
                **self._base_state(),
                "seed_values": tuple(self._seed_values),
                "value": self._value,
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        self._seed_values = [float(value) for value in state["seed_values"]]
        self._value = None if state["value"] is None else float(state["value"])
        if self.seed_policy is EmaSeedPolicy.FIRST_VALID and self._seed_values:
            raise ValueError("FIRST_VALID EMA cannot retain seed values")
        if len(self._seed_values) >= self.seed_period:
            raise ValueError("EMA snapshot contains an oversized seed buffer")
        if self._value is not None and not math.isfinite(self._value):
            raise ValueError("EMA snapshot value must be finite")
