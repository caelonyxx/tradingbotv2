"""Canonical SHA-256 hashing for validated configurations."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any

from momentum_research_lab.config.models import AppConfig


def _canonical(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value != 0 else "0"
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, dict):
        return {str(key): _canonical(value[key]) for key in sorted(value)}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, float):
        raise TypeError("binary floats are not permitted in canonical configuration values")
    if value is None or isinstance(value, (str, int, bool)):
        return value
    raise TypeError(f"unsupported canonical configuration value: {type(value).__name__}")


def _digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        _canonical(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def configuration_hash(config: AppConfig) -> str:
    """Return SHA-256 over every validated configuration field."""
    return _digest(config.model_dump(mode="python"))


def research_configuration_hash(config: AppConfig) -> str:
    """Hash all configured inputs that can affect research/simulation outcomes.

    Environment labels, filesystem locations, logging preferences and the
    application version are excluded. Strategy, data, portfolio, execution,
    validation and reproducibility inputs remain included.
    """
    payload = {
        "schema_version": config.application.schema_version,
        "market_data": config.market_data.model_dump(mode="python"),
        "strategy": config.strategy.model_dump(mode="python"),
        "portfolio": config.portfolio.model_dump(mode="python"),
        "execution": config.execution.model_dump(mode="python"),
        "validation": config.validation.model_dump(mode="python"),
        "reproducibility": config.reproducibility.model_dump(mode="python"),
        "feature_engine": config.feature_engine.model_dump(mode="python"),
        "feature_library": config.feature_library.model_dump(mode="python"),
        "momentum_strategy": config.momentum_strategy.model_dump(mode="python"),
        "strategy_engine": config.strategy_engine.model_dump(mode="python"),
    }
    return _digest(payload)
