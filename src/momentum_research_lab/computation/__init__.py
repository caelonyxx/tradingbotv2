"""Deterministic stateful numerical computation primitives."""

from momentum_research_lab.computation.buffers import (
    RingBuffer,
    RingBufferSnapshot,
    TimeDurationWindowSpec,
)
from momentum_research_lab.computation.operators import (
    EmaSeedPolicy,
    EWMACovariance,
    EWMAMeanTreatment,
    EWMAVariance,
    ExponentialMovingAverage,
    RollingCovariance,
    RollingMean,
    RollingMinMax,
    RollingQuantile,
    RollingVariance,
    WelfordAccumulator,
)
from momentum_research_lab.computation.snapshots import (
    OperatorRegistry,
    OperatorSnapshot,
    build_default_operator_registry,
)
from momentum_research_lab.computation.states import (
    InvalidInputPolicy,
    OperatorResult,
    OperatorStatus,
)

__all__ = [
    "EmaSeedPolicy",
    "EWMACovariance",
    "EWMAMeanTreatment",
    "EWMAVariance",
    "ExponentialMovingAverage",
    "InvalidInputPolicy",
    "OperatorRegistry",
    "OperatorResult",
    "OperatorSnapshot",
    "OperatorStatus",
    "RingBuffer",
    "RingBufferSnapshot",
    "TimeDurationWindowSpec",
    "RollingCovariance",
    "RollingMean",
    "RollingMinMax",
    "RollingQuantile",
    "RollingVariance",
    "WelfordAccumulator",
    "build_default_operator_registry",
]
