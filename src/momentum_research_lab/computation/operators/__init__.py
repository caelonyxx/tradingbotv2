"""Public stateful numerical operators."""

from momentum_research_lab.computation.operators.ema import EmaSeedPolicy, ExponentialMovingAverage
from momentum_research_lab.computation.operators.ewma import (
    EWMACovariance,
    EWMAMeanTreatment,
    EWMAVariance,
)
from momentum_research_lab.computation.operators.rolling_covariance import RollingCovariance
from momentum_research_lab.computation.operators.rolling_mean import RollingMean
from momentum_research_lab.computation.operators.rolling_minmax import RollingMinMax
from momentum_research_lab.computation.operators.rolling_quantile import RollingQuantile
from momentum_research_lab.computation.operators.rolling_variance import RollingVariance
from momentum_research_lab.computation.operators.welford import WelfordAccumulator

__all__ = [
    "EmaSeedPolicy",
    "EWMACovariance",
    "EWMAMeanTreatment",
    "EWMAVariance",
    "ExponentialMovingAverage",
    "RollingCovariance",
    "RollingMean",
    "RollingMinMax",
    "RollingQuantile",
    "RollingVariance",
    "WelfordAccumulator",
]
