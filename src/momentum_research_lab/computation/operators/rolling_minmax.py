"""Exact rolling extrema using monotonic deques with oldest-equal tie policy."""

from __future__ import annotations

from collections import deque
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)


class RollingMinMax(BaseOperator):
    operator_type = "rolling_minmax"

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
        self._minimum: deque[tuple[int, float]] = deque()
        self._maximum: deque[tuple[int, float]] = deque()

    def _reset_state(self) -> None:
        self._buffer.clear()
        self._minimum.clear()
        self._maximum.clear()

    def update(
        self, value: float | int | None, timestamp_ns: int | None = None
    ) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.window_size, self.window_size
            )
        index = self.accepted_count - 1
        self._buffer.append(observation, self.last_timestamp_ns)
        expiration = index - self.window_size
        while self._minimum and self._minimum[0][0] <= expiration:
            self._minimum.popleft()
        while self._maximum and self._maximum[0][0] <= expiration:
            self._maximum.popleft()
        while self._minimum and self._minimum[-1][1] > observation:
            self._minimum.pop()
        while self._maximum and self._maximum[-1][1] < observation:
            self._maximum.pop()
        self._minimum.append((index, observation))
        self._maximum.append((index, observation))
        return self.current()

    def current(self) -> OperatorResult:
        count = len(self._buffer)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(None, OperatorStatus.WARMING_UP, self.window_size, self.window_size)
        return self._result(
            (self._minimum[0][1], self._maximum[0][1]),
            OperatorStatus.VALID,
            self.window_size,
            self.window_size,
        )

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {"window_size": self.window_size, "invalid_policy": self.invalid_policy.value},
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
            raise ValueError("invalid rolling-extrema snapshot")
        self._buffer = RingBuffer(self.window_size)
        self._minimum.clear()
        self._maximum.clear()
        start = self.accepted_count - len(values)
        for offset, (value, timestamp) in enumerate(zip(values, timestamps, strict=True)):
            index = start + offset
            numeric = float(value)
            self._buffer.append(numeric, timestamp)
            while self._minimum and self._minimum[-1][1] > numeric:
                self._minimum.pop()
            while self._maximum and self._maximum[-1][1] < numeric:
                self._maximum.pop()
            self._minimum.append((index, numeric))
            self._maximum.append((index, numeric))
