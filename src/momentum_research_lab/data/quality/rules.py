"""Versioned quality rule configuration."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class QualityRuleSet:
    version: str = "1.0.0"
    require_daily_utc_alignment: bool = True
    validate_taker_buy_bounds: bool = True
    require_nonnegative_trade_count: bool = True

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise ValueError("ruleset version must be nonempty")
