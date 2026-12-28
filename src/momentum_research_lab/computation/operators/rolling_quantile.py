"""Exact rolling quantile using linear order-statistic interpolation."""

from __future__ import annotations

import bisect
import math
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)


class RollingQuantile(BaseOperator):
    operator_type = "rolling_quantile"

    def __init__(
        self,
        window_size: int,
        quantile: float,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size <= 0:
            raise ValueError("window_size must be a positive integer")
        if (
            isinstance(quantile, bool)
            or not isinstance(quantile, (int, float))
            or not 0 <= quantile <= 1
        ):
            raise ValueError("quantile must be in [0, 1]")
        self.window_size = window_size
        self.quantile = float(quantile)
        self.interpolation = "linear"
        self._buffer = RingBuffer(window_size)
        self._sorted: list[float] = []

    def _reset_state(self) -> None:
        self._buffer.clear()
        self._sorted.clear()

    def update(
        self, value: float | int | None, timestamp_ns: int | None = None
    ) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.window_size, self.window_size
            )
        if self._buffer.is_full:
            oldest = self._buffer.oldest
            if oldest is not None:
                index = bisect.bisect_left(self._sorted, oldest)
                if index >= len(self._sorted) or self._sorted[index] != oldest:
                    return self._result(
                        None,
                        OperatorStatus.NUMERICALLY_UNSTABLE,
                        self.window_size,
                        self.window_size,
                    )
                self._sorted.pop(index)
        self._buffer.append(observation, self.last_timestamp_ns)
        bisect.insort(self._sorted, observation)
        return self.current()

    def current(self) -> OperatorResult:
        count = len(self._sorted)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(None, OperatorStatus.WARMING_UP, self.window_size, self.window_size)
        position = (count - 1) * self.quantile
        lower = math.floor(position)
        upper = math.ceil(position)
        fraction = position - lower
        value = self._sorted[lower] * (1.0 - fraction) + self._sorted[upper] * fraction
        return self._result(value, OperatorStatus.VALID, self.window_size, self.window_size)

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {
                "window_size": self.window_size,
                "quantile": self.quantile,
                "invalid_policy": self.invalid_policy.value,
            },
            {
                **self._base_state(),
                "values": self._buffer.to_tuple(),
                "timestamps_ns": self._buffer.timestamps(),
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        values, timestamps = tuple(state["values"]), tuple(state["timestamps_ns"])
        if len(values) > self.window_size or len(values) != len(timestamps):
            raise ValueError("invalid rolling-quantile snapshot")
        self._buffer = RingBuffer(self.window_size)
        self._sorted = []
        for value, timestamp in zip(values, timestamps, strict=True):
            numeric = float(value)
            self._buffer.append(numeric, timestamp)
            bisect.insort(self._sorted, numeric)
