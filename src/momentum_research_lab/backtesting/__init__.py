"""Historical backtest orchestration and deterministic performance analytics."""

from momentum_research_lab.backtesting.analytics import (
    EquityCurvePoint,
    PerformanceMetricConfig,
    PerformanceMetrics,
    TradeRecord,
    TradeStatus,
    aggregate_trades,
    build_equity_curve,
    calculate_performance_metrics,
)

__all__ = [
    "EquityCurvePoint",
    "PerformanceMetricConfig",
    "PerformanceMetrics",
    "TradeRecord",
    "TradeStatus",
    "aggregate_trades",
    "build_equity_curve",
    "calculate_performance_metrics",
]

from momentum_research_lab.backtesting.runner import (
    BacktestDay,
    BacktestDayResult,
    BacktestRunResult,
    BacktestRunner,
)

__all__ += [
    "BacktestDay",
    "BacktestDayResult",
    "BacktestRunResult",
    "BacktestRunner",
]
