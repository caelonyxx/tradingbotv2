"""Numerically stable expanding mean and variance using Welford updates."""

from __future__ import annotations

import math
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)


class WelfordAccumulator(BaseOperator):
    operator_type = "welford"

    def __init__(self, invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT) -> None:
        super().__init__(invalid_policy)
        self._mean = 0.0
        self._m2 = 0.0

    def _reset_state(self) -> None:
        self._mean = 0.0
        self._m2 = 0.0

    @property
    def mean(self) -> float | None:
        return None if self.accepted_count == 0 else self._mean

    def variance(self, ddof: int = 0) -> float | None:
        if isinstance(ddof, bool) or ddof not in (0, 1):
            raise ValueError("ddof must be zero (population) or one (sample)")
        if self.accepted_count <= ddof:
            return None
        value = self._m2 / (self.accepted_count - ddof)
        return max(0.0, value) if value >= -1e-14 else None

    @property
    def population_variance(self) -> float | None:
        return self.variance(0)

    @property
    def sample_variance(self) -> float | None:
        return self.variance(1)

    def update(
        self, value: float | int | None, timestamp_ns: int | None = None
    ) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(None, OperatorStatus.INVALID_INPUT)
        count = self.accepted_count
        delta = observation - self._mean
        mean = self._mean + delta / count
        m2 = self._m2 + delta * (observation - mean)
        if not math.isfinite(mean) or not math.isfinite(m2):
            self.accepted_count -= 1
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        self._mean, self._m2 = mean, max(0.0, m2)
        return self.current()

    def current(self) -> OperatorResult:
        if self.accepted_count == 0:
            return self._result(None, OperatorStatus.EMPTY)
        return self._result(self._mean, OperatorStatus.VALID)

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {"invalid_policy": self.invalid_policy.value},
            {**self._base_state(), "mean": self._mean, "m2": self._m2},
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        self._mean = float(state["mean"])
        self._m2 = float(state["m2"])
        if not math.isfinite(self._mean) or not math.isfinite(self._m2) or self._m2 < 0:
            raise ValueError("invalid Welford snapshot state")
        if self.accepted_count == 0 and (self._mean != 0 or self._m2 != 0):
            raise ValueError("empty Welford snapshot must have zero accumulators")
