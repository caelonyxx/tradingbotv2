"""Immutable strategy outputs; no strategy calculation or portfolio mutation."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId, StrategyId
from momentum_research_lab.domain.primitives import Currency, PortfolioWeight, TimestampNs


@dataclass(frozen=True, slots=True)
class StrategySignal:
    strategy_id: StrategyId
    strategy_version: str
    instrument_id: InstrumentId
    decision_ts_ns: TimestampNs
    signal_direction: SignalDirection
    valid: bool
    signal_value: Decimal | None = None
    source_feature_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.strategy_version.strip():
            raise ValueError("strategy version must be nonempty")
        if self.signal_value is not None and not self.signal_value.is_finite():
            raise ValueError("signal value must be finite")
        if any(not ref.strip() for ref in self.source_feature_refs):
            raise ValueError("feature references must be nonempty")


@dataclass(frozen=True, slots=True)
class TargetWeight:
    instrument_id: InstrumentId
    target_weight: PortfolioWeight
    decision_ts_ns: TimestampNs
    strategy_id: StrategyId


@dataclass(frozen=True, slots=True)
class TargetPortfolio:
    target_weights: tuple[TargetWeight, ...]
    decision_ts_ns: TimestampNs
    strategy_version: str
    account_currency: Currency
    portfolio_id: str
    valid: bool = True

    def __post_init__(self) -> None:
        ids = [item.instrument_id for item in self.target_weights]
        if len(ids) != len(set(ids)):
            raise ValueError("target portfolio contains duplicate instrument identifiers")
        if any(item.decision_ts_ns != self.decision_ts_ns for item in self.target_weights):
            raise ValueError("target weight decision timestamps must match portfolio timestamp")
        if not self.strategy_version.strip() or not self.portfolio_id.strip():
            raise ValueError("strategy version and portfolio id must be nonempty")
