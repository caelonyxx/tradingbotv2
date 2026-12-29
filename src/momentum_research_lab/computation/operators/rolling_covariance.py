"""Pair-aligned rolling covariance with anchored reversible updates."""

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


class RollingCovariance(BaseOperator):
    operator_type = "rolling_covariance"
    REBASE_INTERVAL = 256

    def __init__(
        self,
        window_size: int,
        ddof: int = 1,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(window_size, bool) or not isinstance(window_size, int) or window_size <= 0:
            raise ValueError("window_size must be a positive integer")
        if isinstance(ddof, bool) or ddof not in (0, 1) or window_size <= ddof:
            raise ValueError("ddof must be zero or one and smaller than window_size")
        self.window_size = window_size
        self.ddof = ddof
        self._x = RingBuffer(window_size)
        self._y = RingBuffer(window_size)
        self._origin_x: float | None = None
        self._origin_y: float | None = None
        self._mean_x_delta = 0.0
        self._mean_y_delta = 0.0
        self._co_moment = 0.0

    def _reset_state(self) -> None:
        self._x.clear()
        self._y.clear()
        self._origin_x = self._origin_y = None
        self._mean_x_delta = self._mean_y_delta = self._co_moment = 0.0

    def _recompute(self) -> None:
        xs, ys = self._x.to_tuple(), self._y.to_tuple()
        if not xs:
            self._origin_x = self._origin_y = None
            self._mean_x_delta = self._mean_y_delta = self._co_moment = 0.0
            return
        if self._origin_x is None or self._origin_y is None:
            self._origin_x, self._origin_y = xs[0], ys[0]
        x_deltas = tuple(value - self._origin_x for value in xs)
        y_deltas = tuple(value - self._origin_y for value in ys)
        self._mean_x_delta = math.fsum(x_deltas) / len(xs)
        self._mean_y_delta = math.fsum(y_deltas) / len(ys)
        self._co_moment = math.fsum(
            (x - self._mean_x_delta) * (y - self._mean_y_delta)
            for x, y in zip(x_deltas, y_deltas, strict=True)
        )

    def update(
        self,
        x: float | int | None,
        y: float | int | None,
        timestamp_ns: int | None = None,
    ) -> OperatorResult:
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
                    self._mean_x_delta = self._mean_y_delta = self._co_moment = 0.0
                else:
                    if self._origin_x is None or self._origin_y is None:
                        raise RuntimeError("rolling covariance origins missing")
                    delta_x = old_x - self._origin_x
                    delta_y = old_y - self._origin_y
                    new_mean_x = (len(self._x) * self._mean_x_delta - delta_x) / new_count
                    new_mean_y = (len(self._y) * self._mean_y_delta - delta_y) / new_count
                    self._co_moment -= (delta_x - self._mean_x_delta) * (delta_y - new_mean_y)
                    self._mean_x_delta, self._mean_y_delta = new_mean_x, new_mean_y
        if self._origin_x is None or self._origin_y is None:
            self._origin_x, self._origin_y = value_x, value_y
        self._x.append(value_x, self.last_timestamp_ns)
        self._y.append(value_y, self.last_timestamp_ns)
        count = len(self._x)
        delta_x = (value_x - self._origin_x) - self._mean_x_delta
        delta_y = (value_y - self._origin_y) - self._mean_y_delta
        self._mean_x_delta += delta_x / count
        self._mean_y_delta += delta_y / count
        self._co_moment += delta_x * ((value_y - self._origin_y) - self._mean_y_delta)
        if self.window_size <= 16 or self.accepted_count % self.REBASE_INTERVAL == 0:
            # Small windows use the direct bounded reference path. This avoids
            # reversible-update cancellation dominating their low-magnitude outputs.
            self._recompute()
        else:
            current_x, current_y = self._x.to_tuple(), self._y.to_tuple()
            # Exact covariance is zero when either coordinate is constant.
            # Recompute only on this degenerate boundary to remove reversible-update
            # roundoff without introducing a numerical tolerance or clipping rule.
            if (
                current_x and all(value == current_x[0] for value in current_x)
            ) or (
                current_y and all(value == current_y[0] for value in current_y)
            ):
                self._recompute()
        if not all(
            math.isfinite(value)
            for value in (
                self._mean_x_delta,
                self._mean_y_delta,
                self._co_moment,
            )
        ):
            return self._result(
                None,
                OperatorStatus.NUMERICALLY_UNSTABLE,
                self.window_size,
                self.window_size,
            )
        return self.current()

    def current(self) -> OperatorResult:
        count = len(self._x)
        if count == 0:
            return self._result(None, OperatorStatus.EMPTY, self.window_size, self.window_size)
        if count < self.window_size:
            return self._result(None, OperatorStatus.WARMING_UP, self.window_size, self.window_size)
        value = self._co_moment / (count - self.ddof)
        if not math.isfinite(value):
            return self._result(
                None,
                OperatorStatus.NUMERICALLY_UNSTABLE,
                self.window_size,
                self.window_size,
            )
        return self._result(value, OperatorStatus.VALID, self.window_size, self.window_size)

    def snapshot(self) -> OperatorSnapshot:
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
                "origin_x": self._origin_x,
                "origin_y": self._origin_y,
                "mean_x_delta": self._mean_x_delta,
                "mean_y_delta": self._mean_y_delta,
                "co_moment": self._co_moment,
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
        self._origin_x = None if state["origin_x"] is None else float(state["origin_x"])
        self._origin_y = None if state["origin_y"] is None else float(state["origin_y"])
        self._mean_x_delta = float(state["mean_x_delta"])
        self._mean_y_delta = float(state["mean_y_delta"])
        self._co_moment = float(state["co_moment"])
        if not xs:
            if any(value is not None for value in (self._origin_x, self._origin_y)) or any(
                value != 0
                for value in (
                    self._mean_x_delta,
                    self._mean_y_delta,
                    self._co_moment,
                )
            ):
                raise ValueError("empty rolling-covariance snapshot must have zero state")
            return
        if self._origin_x is None or self._origin_y is None:
            raise ValueError("nonempty rolling-covariance snapshot requires origins")
        x_deltas = tuple(float(value) - self._origin_x for value in xs)
        y_deltas = tuple(float(value) - self._origin_y for value in ys)
        expected_x = math.fsum(x_deltas) / len(xs)
        expected_y = math.fsum(y_deltas) / len(ys)
        expected_c = math.fsum(
            (x - expected_x) * (y - expected_y) for x, y in zip(x_deltas, y_deltas, strict=True)
        )
        if not math.isclose(self._mean_x_delta, expected_x, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("rolling-covariance x mean mismatch")
        if not math.isclose(self._mean_y_delta, expected_y, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("rolling-covariance y mean mismatch")
        if not math.isclose(self._co_moment, expected_c, rel_tol=1e-10, abs_tol=1e-12):
            raise ValueError("rolling-covariance co-moment mismatch")
