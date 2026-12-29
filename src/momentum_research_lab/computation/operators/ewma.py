"""EWMA variance and covariance with explicit mean and seed conventions."""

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


class EWMAMeanTreatment(StrEnum):
    ZERO_MEAN = "ZERO_MEAN"
    RECURSIVE_MEAN = "RECURSIVE_MEAN"


class EWMAVariance(BaseOperator):
    operator_type = "ewma_variance"

    def __init__(
        self,
        decay: float,
        mean_treatment: EWMAMeanTreatment = EWMAMeanTreatment.ZERO_MEAN,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(decay, bool) or not isinstance(decay, (int, float)) or not 0 <= decay < 1:
            raise ValueError("decay must be in [0, 1)")
        self.decay = float(decay)
        self.mean_treatment = EWMAMeanTreatment(mean_treatment)
        self._mean = 0.0
        self._variance = 0.0

    def _reset_state(self) -> None:
        self._mean = self._variance = 0.0

    def seed_zero_mean_variance(
        self, variance: float, timestamp_ns: int | None = None
    ) -> OperatorResult:
        """Seed a zero-mean EWMA from a separately defined initial variance.

        The seed is treated as the operator's first accepted state. The next
        update applies the ordinary EWMA recurrence to the next observation.
        """
        if self.mean_treatment is not EWMAMeanTreatment.ZERO_MEAN:
            raise ValueError("variance seeding is only defined for ZERO_MEAN EWMA")
        if self.accepted_count != 0:
            raise ValueError("EWMA variance can only be seeded before the first update")
        if isinstance(variance, bool) or not isinstance(variance, (int, float)):
            raise ValueError("seed variance must be a finite nonnegative number")
        seed = float(variance)
        if not math.isfinite(seed) or seed < 0:
            raise ValueError("seed variance must be a finite nonnegative number")
        timestamp = self._check_timestamp(timestamp_ns)
        self._mean = 0.0
        self._variance = seed
        self.accepted_count = 1
        self.last_timestamp_ns = timestamp
        self.last_status = OperatorStatus.VALID
        return self.current()

    def update(self, value: float | int | None, timestamp_ns: int | None = None) -> OperatorResult:
        observation = self._prepare(value, timestamp_ns)
        if observation is None:
            return self._result(None, OperatorStatus.INVALID_INPUT)
        if self.accepted_count == 1:
            recursive_mean = self.mean_treatment is EWMAMeanTreatment.RECURSIVE_MEAN
            self._mean = observation if recursive_mean else 0.0
            self._variance = (
                0.0
                if self.mean_treatment is EWMAMeanTreatment.RECURSIVE_MEAN
                else observation * observation
            )
        elif self.mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
            observation_squared = observation * observation
            self._variance = self.decay * self._variance + (1.0 - self.decay) * observation_squared
        else:
            delta = observation - self._mean
            self._variance = self.decay * self._variance + (1.0 - self.decay) * delta * delta
            self._mean = self.decay * self._mean + (1.0 - self.decay) * observation
        if not math.isfinite(self._variance) or not math.isfinite(self._mean):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        return self.current()

    def current(self) -> OperatorResult:
        if self.accepted_count == 0:
            return self._result(None, OperatorStatus.EMPTY)
        if not math.isfinite(self._mean) or not math.isfinite(self._variance):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        return self._result(self._variance, OperatorStatus.VALID)

    @property
    def raw_variance(self) -> float | None:
        return None if self.accepted_count == 0 else self._variance

    @property
    def mean(self) -> float | None:
        return None if self.accepted_count == 0 else self._mean

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {
                "decay": self.decay,
                "mean_treatment": self.mean_treatment.value,
                "invalid_policy": self.invalid_policy.value,
            },
            {**self._base_state(), "mean": self._mean, "variance": self._variance},
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        self._mean, self._variance = float(state["mean"]), float(state["variance"])
        if not math.isfinite(self._mean) or not math.isfinite(self._variance) or self._variance < 0:
            raise ValueError("invalid EWMA variance snapshot")


class EWMACovariance(BaseOperator):
    operator_type = "ewma_covariance"

    def __init__(
        self,
        decay: float,
        mean_treatment: EWMAMeanTreatment = EWMAMeanTreatment.ZERO_MEAN,
        invalid_policy: InvalidInputPolicy = InvalidInputPolicy.REJECT,
    ) -> None:
        super().__init__(invalid_policy)
        if isinstance(decay, bool) or not isinstance(decay, (int, float)) or not 0 <= decay < 1:
            raise ValueError("decay must be in [0, 1)")
        self.decay = float(decay)
        self.mean_treatment = EWMAMeanTreatment(mean_treatment)
        self._mean_x = self._mean_y = self._covariance = 0.0

    def _reset_state(self) -> None:
        self._mean_x = self._mean_y = self._covariance = 0.0

    def update(
        self,
        x: float | int | None,
        y: float | int | None,
        timestamp_ns: int | None = None,
    ) -> OperatorResult:
        pair = self._prepare_pair(x, y, timestamp_ns)
        if pair is None:
            return self._result(None, OperatorStatus.INVALID_INPUT)
        value_x, value_y = pair
        if self.accepted_count == 1:
            if self.mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
                self._covariance = value_x * value_y
            else:
                self._mean_x, self._mean_y = value_x, value_y
                self._covariance = 0.0
        elif self.mean_treatment is EWMAMeanTreatment.ZERO_MEAN:
            product = value_x * value_y
            self._covariance = self.decay * self._covariance + (1.0 - self.decay) * product
        else:
            dx, dy = value_x - self._mean_x, value_y - self._mean_y
            self._covariance = self.decay * self._covariance + (1.0 - self.decay) * dx * dy
            self._mean_x = self.decay * self._mean_x + (1.0 - self.decay) * value_x
            self._mean_y = self.decay * self._mean_y + (1.0 - self.decay) * value_y
        if not all(math.isfinite(v) for v in (self._mean_x, self._mean_y, self._covariance)):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        return self.current()

    def current(self) -> OperatorResult:
        if self.accepted_count == 0:
            return self._result(None, OperatorStatus.EMPTY)
        if not all(
            math.isfinite(value) for value in (self._mean_x, self._mean_y, self._covariance)
        ):
            return self._result(None, OperatorStatus.NUMERICALLY_UNSTABLE)
        return self._result(self._covariance, OperatorStatus.VALID)

    def snapshot(self) -> OperatorSnapshot:
        return self._snapshot(
            {
                "decay": self.decay,
                "mean_treatment": self.mean_treatment.value,
                "invalid_policy": self.invalid_policy.value,
            },
            {
                **self._base_state(),
                "mean_x": self._mean_x,
                "mean_y": self._mean_y,
                "covariance": self._covariance,
            },
        )

    def _restore_state(self, state: dict[str, Any]) -> None:
        self._restore_base_state(state)
        self._mean_x = float(state["mean_x"])
        self._mean_y = float(state["mean_y"])
        self._covariance = float(state["covariance"])
        if not all(math.isfinite(v) for v in (self._mean_x, self._mean_y, self._covariance)):
            raise ValueError("invalid EWMA covariance snapshot")
