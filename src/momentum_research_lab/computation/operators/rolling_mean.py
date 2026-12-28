"""Rolling mean with compensated O(1) updates and deterministic rebasing."""

from __future__ import annotations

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


class RollingMean(BaseOperator):
    operator_type = "rolling_mean"
    REBASE_INTERVAL = 256

    def __init__(
        self,
        window_size: int,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size <= 0:
            raise ValueError("window_size must be a positive integer")
        self.window_size = window_size
        self._buffer = RingBuffer(window_size)
        self._sum = 0.0
        self._compensation = 0.0

    def _reset_state(self) -> None:
        self._buffer.clear()
        self._sum = 0.0
        self._compensation = 0.0

    def _add_compensated(self, value: float) -> None:
        adjusted = value - self._compensation
        total = self._sum + adjusted
        self._compensation = (total - self._sum) - adjusted
        self._sum = total

    def update(
        self, value: float | int | None, timestamp_ns: int | None = None
    ) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.window_size, self.window_size
            )
        evicted = self._buffer.oldest if self._buffer.is_full else None
        if evicted is not None:
            self._add_compensated(-evicted)
        self._buffer.append(observation, self.last_timestamp_ns)
        self._add_compensated(observation)
        if self.accepted_count % self.REBASE_INTERVAL == 0:
            self._sum = math.fsum(self._buffer.to_tuple())
            self._compensation = 0.0
        return self.current()

    def current(self) -> OperatorResult:
        count = len(self._buffer)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(None, OperatorStatus.WARMING_UP, self.window_size, self.window_size)
        value = self._sum / count
        if not math.isfinite(value):
            return self._result(
                None, OperatorStatus.NUMERICALLY_UNSTABLE, self.window_size, self.window_size
            )
        return self._result(value, OperatorStatus.VALID, self.window_size, self.window_size)

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {"window_size": self.window_size, "invalid_policy": self.invalid_policy.value},
            {
                **self._base_state(),
                "values": self._buffer.to_tuple(),
                "timestamps_ns": self._buffer.timestamps(),
                "sum": self._sum,
                "compensation": self._compensation,
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        values = tuple(float(value) for value in state["values"])
        timestamps = tuple(state["timestamps_ns"])
        if len(values) > self.window_size or len(values) != len(timestamps):
            raise ValueError("invalid rolling-mean buffer snapshot")
        self._buffer = RingBuffer(self.window_size)
        for value, timestamp in zip(values, timestamps, strict=True):
            self._buffer.append(value, timestamp)
        self._sum = float(state["sum"])
        self._compensation = float(state["compensation"])
        expected = math.fsum(values)
        if not math.isfinite(self._sum) or not math.isclose(
            self._sum, expected, rel_tol=1e-12, abs_tol=1e-12
        ):
            raise ValueError("rolling-mean snapshot accumulator mismatch")
