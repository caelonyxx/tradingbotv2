"""Explicit registry for safe, typed operator snapshot restoration."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot

if TYPE_CHECKING:
    from momentum_research_lab.computation.base import BaseOperator


class OperatorRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, Callable[[OperatorSnapshot], BaseOperator]] = {}

    def register(
        self,
        operator_type: str,
        factory: Callable[[OperatorSnapshot], BaseOperator],
    ) -> None:
        if not operator_type or operator_type in self._factories:
            raise ValueError("operator type is empty or already registered")
        self._factories[operator_type] = factory

    def restore(self, snapshot: OperatorSnapshot | bytes) -> BaseOperator:
        value = (
            OperatorSnapshot.from_bytes(snapshot)
            if isinstance(snapshot, bytes)
            else snapshot
        )
        try:
            factory = self._factories[value.operator_type]
        except KeyError as exc:
            raise ValueError(f"unregistered operator type: {value.operator_type}") from exc
        return factory(value)

    @property
    def registered_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))


def build_default_operator_registry() -> OperatorRegistry:
    from momentum_research_lab.computation.operators.ema import ExponentialMovingAverage
    from momentum_research_lab.computation.operators.ewma import EWMACovariance, EWMAVariance
    from momentum_research_lab.computation.operators.rolling_covariance import (
        RollingCovariance,
    )
    from momentum_research_lab.computation.operators.rolling_mean import RollingMean
    from momentum_research_lab.computation.operators.rolling_minmax import RollingMinMax
    from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
    from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
    from momentum_research_lab.computation.operators.welford import WelfordAccumulator

    registry = OperatorRegistry()
    for operator in (
        WelfordAccumulator,
        RollingMean,
        RollingVariance,
        RollingCovariance,
        ExponentialMovingAverage,
        EWMAVariance,
        EWMACovariance,
        RollingMinMax,
        RollingQuantile,
    ):
        registry.register(operator.operator_type, operator.from_snapshot)
    return registry
