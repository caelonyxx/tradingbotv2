"""Strict, immutable configuration models for Momentum Research Lab."""

from __future__ import annotations

import math
import re
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, NoReturn

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)


class Environment(StrEnum):
    """Supported local research environments."""

    DEVELOPMENT = "development"
    TESTING = "testing"
    RESEARCH = "research"


class ExecutionModel(StrEnum):
    """Supported initial execution reference conventions."""

    NEXT_BAR_OPEN = "NEXT_BAR_OPEN"
    LEGACY_PREVIOUS_CLOSE_REFERENCE = "LEGACY_PREVIOUS_CLOSE_REFERENCE"


class AllocationPolicy(StrEnum):
    """Supported initial allocation policy."""

    EQUAL_WEIGHT_ACTIVE = "EQUAL_WEIGHT_ACTIVE"


class FrozenDict(dict[str, Any]):
    """A JSON-compatible dictionary that rejects mutation after construction."""

    def __init__(self, value: dict[str, Any]) -> None:
        dict.__init__(self, value)

    def __setitem__(self, key: str, value: Any) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def __delitem__(self, key: str) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def clear(self) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def pop(self, key: str, *args: Any) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def popitem(self) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def setdefault(self, key: str, default: Any = None) -> NoReturn:
        raise TypeError("configuration mappings are immutable")

    def update(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise TypeError("configuration mappings are immutable")


def _freeze_json(value: Any) -> Any:
    """Recursively freeze JSON-compatible parameter structures."""
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise ValueError("strategy parameter mapping keys must be strings")
        return FrozenDict({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("strategy parameter floats must be finite")
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    raise ValueError(f"unsupported strategy parameter value: {type(value).__name__}")


class StrictModel(BaseModel):
    """Shared configuration policy: reject extras and freeze model attributes."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


class ApplicationConfig(StrictModel):
    """Application identity and configuration schema version."""

    application_name: StrictStr = "Momentum Research Lab"
    environment: Environment
    application_version: StrictStr = "0.1.0"
    schema_version: StrictInt = 1

    @field_validator("application_name", "application_version")
    @classmethod
    def nonempty_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("value must not be empty")
        return value

    @field_validator("schema_version")
    @classmethod
    def supported_schema(cls, value: int) -> int:
        if value != 1:
            raise ValueError(f"unsupported configuration schema_version: {value}; supported: 1")
        return value


class PathsConfig(StrictModel):
    """Filesystem locations; resolving these paths never creates directories."""

    project_root: StrictStr
    data_root: StrictStr
    dataset_root: StrictStr
    experiment_root: StrictStr
    log_root: StrictStr
    cache_root: StrictStr

    @field_validator(
        "project_root", "data_root", "dataset_root", "experiment_root", "log_root", "cache_root"
    )
    @classmethod
    def valid_path_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("path values must not be empty")
        if "\x00" in value:
            raise ValueError("path values must not contain NUL")
        return value

    def resolved(self) -> dict[str, Path]:
        """Resolve relative paths against project_root without filesystem side effects.

        Absolute child paths are preserved. Relative child paths that escape the
        resolved project root are rejected.
        """
        root = Path(self.project_root).expanduser()
        if not root.is_absolute():
            root = (Path.cwd() / root).resolve()
        else:
            root = root.resolve()
        resolved: dict[str, Path] = {"project_root": root}
        for name in ("data_root", "dataset_root", "experiment_root", "log_root", "cache_root"):
            candidate = Path(getattr(self, name)).expanduser()
            if candidate.is_absolute():
                resolved[name] = candidate.resolve()
                continue
            target = (root / candidate).resolve()
            if not target.is_relative_to(root):
                raise ValueError(f"{name} escapes project_root: {candidate}")
            resolved[name] = target
        return resolved


class LoggingConfig(StrictModel):
    """Logging preferences; this model does not configure logging."""

    level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    format: Literal["text", "json"] = "json"
    output: StrictStr = "stderr"
    include_timestamp: StrictBool = True
    include_run_id: StrictBool = True
    redact_sensitive_fields: StrictBool = True
    timezone: Literal["UTC"] = "UTC"

    @field_validator("output")
    @classmethod
    def nonempty_output(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("logging output must not be empty")
        return value


class ReproducibilityConfig(StrictModel):
    """Explicit reproducibility controls; deterministic_mode is not a bitwise promise."""

    random_seed: StrictInt | None = Field(default=None, ge=0, le=2**32 - 1)
    deterministic_mode: StrictBool = True
    configuration_hash_algorithm: Literal["sha256"] = "sha256"
    record_software_versions: StrictBool = True


class MarketDataConfig(StrictModel):
    """Initial Binance Spot, daily UTC, USDT market-data conventions."""

    default_venue: Literal["binance_spot"] = "binance_spot"
    default_interval: Literal["1d"] = "1d"
    canonical_timezone: Literal["UTC"] = "UTC"
    base_currency: Literal["USDT"] = "USDT"
    missing_observation_policy: Literal["INVALIDATE_WINDOW", "HALT"] = "INVALIDATE_WINDOW"
    duplicate_observation_policy: Literal["FAIL"] = "FAIL"


class StrategyConfig(StrictModel):
    """Generic strategy identity with recursively immutable JSON parameters."""

    strategy_id: StrictStr = "momentum_long_flat"
    strategy_version: StrictStr = "1.0.0"
    parameters: dict[StrictStr, Any] = Field(default_factory=lambda: {"lookback": 28})
    instruments: tuple[StrictStr, ...] = ()
    decision_interval: Literal["1d"] = "1d"

    @field_validator("strategy_id", "strategy_version")
    @classmethod
    def valid_identifier_text(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            raise ValueError("must be a non-empty stable identifier (max 128 characters)")
        return value

    @field_validator("parameters", mode="after")
    @classmethod
    def freeze_parameters(cls, value: dict[str, Any]) -> dict[str, Any]:
        frozen = _freeze_json(value)
        if not isinstance(frozen, FrozenDict):
            raise ValueError("parameters must be a mapping")
        return frozen

    @field_validator("instruments")
    @classmethod
    def unique_instruments(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() for item in value):
            raise ValueError("instrument identifiers must not be empty")
        if len(set(value)) != len(value):
            raise ValueError("instrument identifiers must be unique")
        return value


class PortfolioConfig(StrictModel):
    """Initial long-only, unleveraged portfolio assumptions."""

    initial_capital: Decimal = Decimal("10000")
    account_currency: Literal["USDT"] = "USDT"
    allocation_policy: AllocationPolicy = AllocationPolicy.EQUAL_WEIGHT_ACTIVE
    max_gross_exposure: Decimal = Decimal("1")
    max_net_exposure: Decimal = Decimal("1")
    allow_short: StrictBool = False
    allow_leverage: StrictBool = False

    @field_validator("initial_capital", "max_gross_exposure", "max_net_exposure", mode="before")
    @classmethod
    def exact_decimal(cls, value: Any) -> Decimal:
        if isinstance(value, bool) or isinstance(value, float):
            raise ValueError(
                "financial configuration values must be Decimal, integer, or decimal text"
            )
        try:
            result = value if isinstance(value, Decimal) else Decimal(str(value))
        except Exception as exc:
            raise ValueError("invalid Decimal value") from exc
        if not result.is_finite():
            raise ValueError("Decimal values must be finite")
        return result

    @model_validator(mode="after")
    def validate_exposure(self) -> PortfolioConfig:
        if self.initial_capital <= 0:
            raise ValueError("initial_capital must be greater than zero")
        if not Decimal("0") <= self.max_gross_exposure <= Decimal("1") and not self.allow_leverage:
            raise ValueError("max_gross_exposure must be in [0, 1] when leverage is disabled")
        if not Decimal("0") <= self.max_net_exposure <= Decimal("1"):
            raise ValueError("max_net_exposure must be in [0, 1]")
        if self.allow_short:
            raise ValueError("shorting is outside the initial LONG/FLAT spot baseline")
        if self.allow_leverage:
            raise ValueError("leverage is outside the initial unleveraged spot baseline")
        return self


class ExecutionConfig(StrictModel):
    """Named, explicit execution-cost assumptions; never a venue fee schedule."""

    execution_model: ExecutionModel = ExecutionModel.NEXT_BAR_OPEN
    commission_bps: Decimal = Decimal("10")
    slippage_bps: Decimal = Decimal("5")
    explicit_spread_bps: Decimal = Decimal("0")
    market_impact_model: Literal["NONE"] = "NONE"
    funding_model: Literal["NOT_APPLICABLE_SPOT"] = "NOT_APPLICABLE_SPOT"
    execution_reference: Literal["NEXT_BAR_OPEN", "PREVIOUS_CLOSE"] = "NEXT_BAR_OPEN"
    cost_profile_id: str = "illustrative_v1"

    @field_validator("commission_bps", "slippage_bps", "explicit_spread_bps", mode="before")
    @classmethod
    def exact_nonnegative_decimal(cls, value: Any) -> Decimal:
        if isinstance(value, bool) or isinstance(value, float):
            raise ValueError("cost assumptions must be Decimal, integer, or decimal text")
        try:
            result = value if isinstance(value, Decimal) else Decimal(str(value))
        except Exception as exc:
            raise ValueError("invalid Decimal cost assumption") from exc
        if not result.is_finite() or result < 0:
            raise ValueError("cost assumptions must be finite and nonnegative")
        return result

    @field_validator("cost_profile_id")
    @classmethod
    def nonempty_profile_id(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
            raise ValueError("cost_profile_id must be a stable non-empty identifier")
        return value

    @model_validator(mode="after")
    def validate_execution_contract(self) -> ExecutionConfig:
        if self.explicit_spread_bps != 0:
            raise ValueError("explicit spread must be zero for the initial OHLCV-only model")
        if self.execution_model is ExecutionModel.NEXT_BAR_OPEN:
            if self.execution_reference != "NEXT_BAR_OPEN":
                raise ValueError("NEXT_BAR_OPEN requires execution_reference=NEXT_BAR_OPEN")
        elif self.execution_reference != "PREVIOUS_CLOSE":
            raise ValueError(
                "LEGACY_PREVIOUS_CLOSE_REFERENCE requires execution_reference=PREVIOUS_CLOSE"
            )
        return self


class ValidationConfig(StrictModel):
    """Research validation conventions and explicit opt-in switches."""

    annualization_days: Decimal = Decimal("365.25")
    walk_forward_enabled: StrictBool = False
    purge_enabled: StrictBool = False
    embargo_enabled: StrictBool = False
    strict_data_validation: StrictBool = True
    leakage_tests_enabled: StrictBool = True

    @field_validator("annualization_days", mode="before")
    @classmethod
    def exact_annualization(cls, value: Any) -> Decimal:
        if isinstance(value, bool) or isinstance(value, float):
            raise ValueError("annualization_days must be Decimal, integer, or decimal text")
        result = value if isinstance(value, Decimal) else Decimal(str(value))
        if not result.is_finite() or result <= 0:
            raise ValueError("annualization_days must be finite and positive")
        return result

    @model_validator(mode="after")
    def purge_requires_walk_forward(self) -> ValidationConfig:
        if (self.purge_enabled or self.embargo_enabled) and not self.walk_forward_enabled:
            raise ValueError("purge and embargo require walk_forward_enabled=true")
        return self


class SchedulerConfig(StrictModel):
    """Deterministic scheduler policies; all result-affecting values are immutable."""

    event_ordering_policy: Literal["BARRIER_PRIORITY_SEQUENCE_V1"] = "BARRIER_PRIORITY_SEQUENCE_V1"
    queue_capacity: StrictInt = Field(default=1_000_000, ge=1)
    late_event_policy: Literal["REJECT", "REQUIRE_REPLAY"] = "REJECT"
    derived_event_limit: StrictInt = Field(default=1_000, ge=1)
    max_cascade_depth: StrictInt = Field(default=100, ge=1)
    watermark_policy: Literal["EXPLICIT_SOURCE_MIN", "DATASET_BOUNDARY"] = "EXPLICIT_SOURCE_MIN"
    allowed_lateness_ns: StrictInt = Field(default=0, ge=0)
    timer_policy: Literal["SIMULATION_TIME_ONLY"] = "SIMULATION_TIME_ONLY"
    sequence_gap_policy: Literal["RECORD_ANOMALY", "FAIL"] = "RECORD_ANOMALY"
    strict_deterministic_mode: StrictBool = True
    default_source_priorities: dict[StrictStr, StrictInt] = Field(default_factory=dict)

    @field_validator("default_source_priorities", mode="after")
    @classmethod
    def freeze_source_priorities(cls, value: dict[str, int]) -> dict[str, int]:
        if any(not key.strip() for key in value):
            raise ValueError("source priority identifiers must be nonempty")
        return FrozenDict(value)


class FeatureEngineConfig(StrictModel):
    """Feature computation policies that affect research outputs."""

    enabled_features: tuple[StrictStr, ...] = ()
    strict_pit: StrictBool = True
    cache_enabled: StrictBool = True
    cache_policy: Literal["CONTENT_ADDRESSED_V1"] = "CONTENT_ADDRESSED_V1"
    invalidation_policy: Literal["REVISION_AND_LINEAGE"] = "REVISION_AND_LINEAGE"
    warmup_policy: Literal["FULL_CONTIGUOUS_WINDOW"] = "FULL_CONTIGUOUS_WINDOW"
    numerical_profile: StrictStr = "float64-stage5-v1"

    @field_validator("enabled_features")
    @classmethod
    def unique_features(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() for item in value) or len(value) != len(set(value)):
            raise ValueError("enabled_features must contain unique nonempty identifiers")
        return value


class FeatureLibraryConfig(StrictModel):
    """Versioned initial feature-library parameters."""

    momentum_windows: tuple[StrictInt, ...] = (7, 14, 28, 56, 90)
    realized_volatility_windows: tuple[StrictInt, ...] = (20, 30, 60)
    ewma_decay: Decimal = Decimal("0.94")
    ewma_initialization_count: StrictInt = 30
    sma_windows: tuple[StrictInt, ...] = (20, 50, 100)
    volume_windows: tuple[StrictInt, ...] = (20, 30, 60)
    volume_zscore_window: StrictInt = 30
    drawdown_window: StrictInt = 90
    volatility_regime_window: StrictInt = 252

    @field_validator("ewma_decay", mode="before")
    @classmethod
    def exact_ewma_decay(cls, value: Any) -> Decimal:
        if isinstance(value, (bool, float)):
            raise ValueError("ewma_decay must be Decimal, integer, or decimal text")
        result = value if isinstance(value, Decimal) else Decimal(str(value))
        if not result.is_finite() or not Decimal("0") <= result < Decimal("1"):
            raise ValueError("ewma_decay must be finite and in [0, 1)")
        return result

    @field_validator(
        "momentum_windows", "realized_volatility_windows", "sma_windows", "volume_windows"
    )
    @classmethod
    def positive_unique_windows(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(item <= 0 for item in value) or len(value) != len(set(value)):
            raise ValueError("feature windows must be positive and unique")
        return value

    @field_validator(
        "ewma_initialization_count",
        "volume_zscore_window",
        "drawdown_window",
        "volatility_regime_window",
    )
    @classmethod
    def positive_window(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("feature initialization and window counts must be positive")
        return value


class MomentumStrategyConfig(StrictModel):
    """Exact LONG/FLAT 28-period momentum baseline configuration."""

    strategy_id: StrictStr = "momentum_28d"
    strategy_version: StrictStr = "1.0.0"
    lookback_period: StrictInt = 28
    long_threshold: Decimal = Decimal("0")
    decision_interval: Literal["1d"] = "1d"
    missing_data_policy: Literal["REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"] = (
        "REQUIRE_CONTIGUOUS_DAILY_OBSERVATIONS"
    )

    @field_validator("lookback_period")
    @classmethod
    def positive_lookback(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("momentum lookback must be positive")
        return value

    @field_validator("long_threshold", mode="before")
    @classmethod
    def exact_threshold(cls, value: Any) -> Decimal:
        if isinstance(value, (bool, float)):
            raise ValueError("long_threshold must be Decimal, integer, or decimal text")
        result = value if isinstance(value, Decimal) else Decimal(str(value))
        if not result.is_finite():
            raise ValueError("long_threshold must be finite")
        return result


class StrategyEngineConfig(StrictModel):
    """Explicit multi-instrument proposal policy.

    STRICT_ALL_ELIGIBLE governs unknown historical universe membership only;
    per-instrument feature/decision invalidity is always isolated by ADR D-042.
    """

    instrument_universe: tuple[StrictStr, ...] = ()
    quote_currency: Literal["USDT"] = "USDT"
    completeness_policy: Literal["STRICT_ALL_ELIGIBLE", "VALID_SUBSET"] = "STRICT_ALL_ELIGIBLE"
    allocation_policy: Literal["EQUAL_WEIGHT_ACTIVE"] = "EQUAL_WEIGHT_ACTIVE"
    decision_interval: Literal["1d"] = "1d"
    execution_boundary: Literal["NEXT_DAILY_OPEN"] = "NEXT_DAILY_OPEN"

    @field_validator("instrument_universe")
    @classmethod
    def unique_universe(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if any(not item.strip() for item in value) or len(value) != len(set(value)):
            raise ValueError("instrument universe must contain unique nonempty IDs")
        return tuple(sorted(value))


class AppConfig(StrictModel):
    """Complete, immutable application configuration."""

    application: ApplicationConfig
    paths: PathsConfig
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    reproducibility: ReproducibilityConfig = Field(default_factory=ReproducibilityConfig)
    market_data: MarketDataConfig = Field(default_factory=MarketDataConfig)
    strategy: StrategyConfig = Field(default_factory=StrategyConfig)
    portfolio: PortfolioConfig = Field(default_factory=PortfolioConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    validation: ValidationConfig = Field(default_factory=ValidationConfig)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    feature_engine: FeatureEngineConfig = Field(default_factory=FeatureEngineConfig)
    feature_library: FeatureLibraryConfig = Field(default_factory=FeatureLibraryConfig)
    momentum_strategy: MomentumStrategyConfig = Field(default_factory=MomentumStrategyConfig)
    strategy_engine: StrategyEngineConfig = Field(default_factory=StrategyEngineConfig)

    @model_validator(mode="after")
    def cross_section_consistency(self) -> AppConfig:
        if self.market_data.base_currency != self.portfolio.account_currency:
            raise ValueError("market_data.base_currency must match portfolio.account_currency")
        if self.strategy.decision_interval != self.market_data.default_interval:
            raise ValueError("strategy.decision_interval must match market_data.default_interval")
        if self.momentum_strategy.decision_interval != self.market_data.default_interval:
            raise ValueError(
                "momentum_strategy.decision_interval must match market_data.default_interval"
            )
        if self.strategy_engine.decision_interval != self.market_data.default_interval:
            raise ValueError(
                "strategy_engine.decision_interval must match market_data.default_interval"
            )
        if (
            self.strategy.instruments
            and self.strategy_engine.instrument_universe
            and tuple(sorted(self.strategy.instruments))
            != self.strategy_engine.instrument_universe
        ):
            raise ValueError(
                "strategy.instruments must match strategy_engine.instrument_universe"
            )
        if self.strategy_engine.quote_currency != self.portfolio.account_currency.code:
            raise ValueError("strategy_engine.quote_currency must match portfolio account currency")
        return self
