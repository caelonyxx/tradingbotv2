"""Rolling variance with reversible Welford updates and deterministic rebasing."""

from __future__ import annotations

import math
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.states import InvalidInputPolicy, OperatorStatus


class RollingVariance(BaseOperator):
    operator_type = "rolling_variance"
    REBASE_INTERVAL = 32

    def __init__(
        self,
        window_size: int,
        ddof: int = 0,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if (
            isinstance(window_size, bool)
            or not isinstance(window_size, int)
            or window_size <= 0
        ):
            raise ValueError("window_size must be a positive integer")
        if ddof not in (0, 1) or window_size <= ddof:
            raise ValueError("ddof must be zero or one and smaller than window_size")
        self.window_size = window_size
        self.ddof = ddof
        self._buffer = RingBuffer(window_size)
        self._mean = 0.0
        self._m2 = 0.0

    def _reset_state(self) -> None:
        self._buffer.clear()
        self._mean = 0.0
        self._m2 = 0.0

    def _recompute(self) -> None:
        values = self._buffer.to_tuple()
        if not values:
            self._mean = 0.0
            self._m2 = 0.0
            return
        self._mean = math.fsum(values) / len(values)
        self._m2 = math.fsum((value - self._mean) ** 2 for value in values)

    def _remove_oldest(self, value: float) -> None:
        old_count = len(self._buffer)
        new_count = old_count - 1
        if new_count == 0:
            self._mean = 0.0
            self._m2 = 0.0
            return
        new_mean = (old_count * self._mean - value) / new_count
        new_m2 = self._m2 - (value - self._mean) * (value - new_mean)
        tolerance = 64.0 * math.ulp(max(abs(self._m2), abs(value * value), 1.0))
        if new_m2 < 0 and abs(new_m2) <= tolerance:
            new_m2 = 0.0
        self._mean, self._m2 = new_mean, new_m2

    def _add(self, value: float) -> None:
        count = len(self._buffer)
        delta = value - self._mean
        self._mean += delta / count
        self._m2 += delta * (value - self._mean)

    def update(self, value: float | int | None, timestamp_ns: int | None = None):
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.window_size, self.window_size
            )
        if self._buffer.is_full:
            oldest = self._buffer.oldest
            if oldest is not None:
                self._remove_oldest(oldest)
        self._buffer.append(observation, self.last_timestamp_ns)
        self._add(observation)
        if self.accepted_count % self.REBASE_INTERVAL == 0 or self._m2 < 0:
            self._recompute()
        if not math.isfinite(self._mean) or not math.isfinite(self._m2) or self._m2 < 0:
            return self._result(
                None, OperatorStatus.NUMERICALLY_UNSTABLE, self.window_size, self.window_size
            )
        return self.current()

    def current(self):
        count = len(self._buffer)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(
                None, OperatorStatus.WARMING_UP, self.window_size, self.window_size
            )
        variance = self._m2 / (count - self.ddof)
        if not math.isfinite(variance) or variance < 0:
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE, self.window_size, self.window_size)
        return self._result(variance, OperatorStatus.VALID, self.window_size, self.window_size)

    @property
    def standard_deviation(self) -> float | None:
        result = self.current()
        return (
            None
            if not result.is_valid or result.value is None
            else math.sqrt(float(result.value))
        )

    def snapshot(self):
        return self._snapshot(
            {
                "window_size": self.window_size,
                "ddof": self.ddof,
                "invalid_policy": self.invalid_policy.value,
            },
            {
                **self._base_state(),
                "values": self._buffer.to_tuple(),
                "timestamps_ns": self._buffer.timestamps(),
                "mean": self._mean,
                "m2": self._m2,
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        values = tuple(float(value) for value in state["values"])
        timestamps = tuple(state["timestamps_ns"])
        if len(values) > self.window_size or len(values) != len(timestamps):
            raise ValueError("invalid rolling-variance buffer snapshot")
        self._buffer = RingBuffer(self.window_size)
        for value, timestamp in zip(values, timestamps, strict=True):
            self._buffer.append(value, timestamp)
        self._mean = float(state["mean"])
        self._m2 = float(state["m2"])
        expected_mean = math.fsum(values) / len(values) if values else 0.0
        expected_m2 = math.fsum((value - expected_mean) ** 2 for value in values)
        if not math.isclose(self._mean, expected_mean, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("rolling-variance snapshot mean mismatch")
        if not math.isclose(self._m2, expected_m2, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("rolling-variance snapshot M2 mismatch")
