"""Independent reference for the categorical descriptive market-state product."""

from __future__ import annotations


def combined_market_state(trend: str, volatility: str, momentum: str) -> str:
    if trend not in {"UP", "DOWN", "FLAT"}:
        raise ValueError("unsupported trend regime")
    if volatility not in {"HIGH", "NORMAL"}:
        raise ValueError("unsupported volatility regime")
    if momentum not in {"POSITIVE", "NON_POSITIVE"}:
        raise ValueError("unsupported momentum regime")
    return f"{trend}_{volatility}_{momentum}"
