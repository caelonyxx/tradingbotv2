"""Pair-aligned rolling sample/population covariance."""

from __future__ import annotations

import math
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.states import InvalidInputPolicy, OperatorStatus


class RollingCovariance(BaseOperator):
    operator_type = "rolling_covariance"
    REBASE_INTERVAL = 32

    def __init__(
        self,
        window_size: int,
        ddof: int = 1,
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
        self._x = RingBuffer(window_size)
        self._y = RingBuffer(window_size)
        self._mean_x = 0.0
        self._mean_y = 0.0
        self._c = 0.0

    def _reset_state(self) -> None:
        self._x.clear()
        self._y.clear()
        self._mean_x = self._mean_y = self._c = 0.0

    def _recompute(self) -> None:
        xs, ys = self._x.to_tuple(), self._y.to_tuple()
        if not xs:
            self._mean_x = self._mean_y = self._c = 0.0
            return
        count = len(xs)
        self._mean_x = math.fsum(xs) / count
        self._mean_y = math.fsum(ys) / count
        self._c = math.fsum(
            (x - self._mean_x) * (y - self._mean_y) for x, y in zip(xs, ys, strict=True)
        )

    def update(
        self,
        x: float | int | None,
        y: float | int | None,
        timestamp_ns: int | None = None,
    ):
        pair = self._prepare_pair(x, y, timestamp_ns)
        if pair is None:
            return self._result(
                None, OperatorStatus.INVALID_INPUT, self.window_size, self.window_size
            )
        value_x, value_y = pair
        if self._x.is_full:
            old_x, old_y = self._x.oldest, self._y.oldest
            if old_x is not None and old_y is not None:
                new_count = len(self._x) - 1
                if new_count == 0:
                    self._mean_x = self._mean_y = self._c = 0.0
                else:
                    new_mean_x = (len(self._x) * self._mean_x - old_x) / new_count
                    new_mean_y = (len(self._y) * self._mean_y - old_y) / new_count
                    self._c -= (old_x - self._mean_x) * (old_y - new_mean_y)
                    self._mean_x, self._mean_y = new_mean_x, new_mean_y
        self._x.append(value_x, self.last_timestamp_ns)
        self._y.append(value_y, self.last_timestamp_ns)
        count = len(self._x)
        delta_x = value_x - self._mean_x
        delta_y = value_y - self._mean_y
        self._mean_x += delta_x / count
        self._mean_y += delta_y / count
        self._c += delta_x * (value_y - self._mean_y)
        if self.accepted_count % self.REBASE_INTERVAL == 0:
            self._recompute()
        if not all(math.isfinite(v) for v in (self._mean_x, self._mean_y, self._c)):
            return self._result(
                None, OperatorStatus.NUMERICALLY_UNSTABLE, self.window_size, self.window_size
            )
        return self.current()

    def current(self):
        count = len(self._x)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(
                None, OperatorStatus.WARMING_UP, self.window_size, self.window_size
            )
        value = self._c / (count - self.ddof)
        if not math.isfinite(value):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE, self.window_size, self.window_size)
        return self._result(value, OperatorStatus.VALID, self.window_size, self.window_size)

    def snapshot(self):
        return self._snapshot(
            {
                "window_size": self.window_size,
                "ddof": self.ddof,
                "invalid_policy": self.invalid_policy.value,
            },
            {
                **self._base_state(),
                "x_values": self._x.to_tuple(),
                "y_values": self._y.to_tuple(),
                "timestamps_ns": self._x.timestamps(),
                "mean_x": self._mean_x,
                "mean_y": self._mean_y,
                "co_moment": self._c,
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        xs, ys = tuple(state["x_values"]), tuple(state["y_values"])
        timestamps = tuple(state["timestamps_ns"])
        if len(xs) > self.window_size or len(xs) != len(ys) or len(xs) != len(timestamps):
            raise ValueError("invalid rolling-covariance buffer snapshot")
        self._x, self._y = RingBuffer(self.window_size), RingBuffer(self.window_size)
        for x, y, timestamp in zip(xs, ys, timestamps, strict=True):
            self._x.append(float(x), timestamp)
            self._y.append(float(y), timestamp)
        self._mean_x = float(state["mean_x"])
        self._mean_y = float(state["mean_y"])
        self._c = float(state["co_moment"])
        expected_x = math.fsum(xs) / len(xs) if xs else 0.0
        expected_y = math.fsum(ys) / len(ys) if ys else 0.0
        expected_c = math.fsum(
            (x - expected_x) * (y - expected_y)
            for x, y in zip(xs, ys, strict=True)
        )
        if not math.isclose(self._mean_x, expected_x, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("rolling-covariance x mean mismatch")
        if not math.isclose(self._mean_y, expected_y, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("rolling-covariance y mean mismatch")
        if not math.isclose(self._c, expected_c, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("rolling-covariance co-moment mismatch")
