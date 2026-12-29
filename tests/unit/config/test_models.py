"""Configuration model validation and immutability tests."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from momentum_research_lab.config.hashing import research_configuration_hash
from momentum_research_lab.config.loader import ConfigurationLoadError, load_config
from momentum_research_lab.config.models import (
    AppConfig,
    ExecutionConfig,
    FeatureEngineConfig,
    FeatureLibraryConfig,
    MomentumStrategyConfig,
    PortfolioConfig,
    StrategyEngineConfig,
)

BASE = "configs/base.yaml"


def test_base_configuration_is_valid() -> None:
    config = load_config(BASE, environment={})
    assert config.application.environment.value == "development"
    assert config.execution.execution_model.value == "NEXT_BAR_OPEN"
    assert config.portfolio.initial_capital == Decimal("10000")


@pytest.mark.parametrize(
    "profile,environment",
    [
        ("development.yaml", "development"),
        ("research.yaml", "research"),
        ("testing.yaml", "testing"),
    ],
)
def test_named_profiles_are_valid(profile: str, environment: str) -> None:
    config = load_config(BASE, f"configs/profiles/{profile}", environment={})
    assert config.application.environment.value == environment


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        AppConfig.model_validate(
            {
                "application": {"environment": "development", "unknown": 1},
                "paths": {
                    "project_root": ".",
                    "data_root": "data",
                    "dataset_root": "data/datasets",
                    "experiment_root": "experiments",
                    "log_root": "logs",
                    "cache_root": ".cache",
                },
                "unexpected": True,
            }
        )


def test_missing_required_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        AppConfig.model_validate({"application": {"environment": "development"}})


def test_invalid_environment_enum_is_rejected() -> None:
    with pytest.raises(ConfigurationLoadError):
        load_config(BASE, environment={}, overrides={"application": {"environment": "production"}})


def test_invalid_currency_is_rejected() -> None:
    with pytest.raises(ConfigurationLoadError):
        load_config(BASE, environment={}, overrides={"portfolio": {"account_currency": "USD"}})


def test_negative_cost_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ExecutionConfig(commission_bps=Decimal("-0.1"))


def test_non_decimal_float_cost_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ExecutionConfig(commission_bps=1.25)


def test_exposure_above_one_is_rejected_without_leverage() -> None:
    with pytest.raises(ValidationError):
        PortfolioConfig(max_gross_exposure=Decimal("1.01"))


def test_short_and_leverage_are_rejected() -> None:
    with pytest.raises(ValidationError):
        PortfolioConfig(allow_short=True)
    with pytest.raises(ValidationError):
        PortfolioConfig(allow_leverage=True)


def test_nested_strategy_parameters_are_immutable() -> None:
    config = load_config(BASE, environment={})
    with pytest.raises(TypeError):
        config.strategy.parameters["lookback"] = 30
    with pytest.raises(TypeError):
        config.strategy.parameters["nested"] = {"value": 1}


def test_config_models_are_frozen() -> None:
    config = load_config(BASE, environment={})
    with pytest.raises(ValidationError):
        config.portfolio.initial_capital = Decimal("1")


def test_scheduler_configuration_is_typed_and_immutable() -> None:
    config = load_config(BASE, environment={})
    assert config.scheduler.queue_capacity == 1_000_000
    assert config.scheduler.event_ordering_policy == "BARRIER_PRIORITY_SEQUENCE_V1"
    with pytest.raises(TypeError):
        config.scheduler.default_source_priorities["market-data"] = 1
    with pytest.raises(ValidationError):
        config.scheduler.queue_capacity = 100


@pytest.mark.parametrize(
    "overrides",
    [
        {"scheduler": {"queue_capacity": 0}},
        {"scheduler": {"allowed_lateness_ns": -1}},
        {"scheduler": {"max_cascade_depth": 0}},
        {"scheduler": {"late_event_policy": "REORDER_COMMITTED"}},
        {"scheduler": {"default_source_priorities": {"": 1}}},
    ],
)
def test_invalid_scheduler_configuration_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ConfigurationLoadError):
        load_config(BASE, environment={}, overrides=overrides)


def test_stage5_configuration_defaults_and_hash_coverage() -> None:
    config = load_config(BASE, environment={})
    assert config.feature_engine.strict_pit is True
    assert config.feature_engine.cache_enabled is True
    assert config.feature_library.ewma_decay == Decimal("0.94")
    assert config.momentum_strategy.lookback_period == 28
    assert config.strategy_engine.quote_currency == "USDT"
    changed = config.model_copy(
        update={"feature_engine": config.feature_engine.model_copy(update={"cache_enabled": False})}
    )
    assert research_configuration_hash(config) != research_configuration_hash(changed)


def test_stage5_configuration_rejects_invalid_parameters() -> None:
    with pytest.raises(ValidationError):
        FeatureEngineConfig(enabled_features=("f.one", "f.one"))
    with pytest.raises(ValidationError):
        FeatureEngineConfig(cache_enabled=1)
    with pytest.raises(ValidationError):
        FeatureLibraryConfig(momentum_windows=(7, 7))
    with pytest.raises(ValidationError):
        FeatureLibraryConfig(ewma_decay=Decimal("1"))
    with pytest.raises(ValidationError):
        MomentumStrategyConfig(lookback_period=0)
    with pytest.raises(ValidationError):
        MomentumStrategyConfig(long_threshold=0.1)
    with pytest.raises(ValidationError):
        StrategyEngineConfig(instrument_universe=("BTCUSDT", "BTCUSDT"))
    with pytest.raises(ValidationError):
        StrategyEngineConfig(quote_currency="BTC")


def test_strategy_engine_canonicalizes_instrument_universe() -> None:
    config = StrategyEngineConfig(instrument_universe=("ETHUSDT", "BTCUSDT"))
    assert config.instrument_universe == ("BTCUSDT", "ETHUSDT")
    assert config.completeness_policy == "STRICT_ALL_ELIGIBLE"


def test_stage54_universe_must_match_legacy_strategy_universe_when_both_set() -> None:
    base = load_config(BASE, environment={})
    payload = base.model_dump(mode="python")
    payload["strategy"]["instruments"] = ("BTCUSDT", "ETHUSDT")
    payload["strategy_engine"]["instrument_universe"] = ("ETHUSDT", "BTCUSDT")
    valid = AppConfig.model_validate(payload)
    assert valid.strategy_engine.instrument_universe == ("BTCUSDT", "ETHUSDT")

    payload["strategy_engine"]["instrument_universe"] = ("SOLUSDT",)
    with pytest.raises(ValidationError, match="must match"):
        AppConfig.model_validate(payload)
