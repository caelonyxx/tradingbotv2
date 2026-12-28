"""Configuration digest stability and sensitivity tests."""

from momentum_research_lab.config.hashing import configuration_hash, research_configuration_hash
from momentum_research_lab.config.loader import load_config


def test_hashes_are_stable() -> None:
    first = load_config("configs/base.yaml", environment={})
    second = load_config("configs/base.yaml", environment={})
    assert configuration_hash(first) == configuration_hash(second)
    assert research_configuration_hash(first) == research_configuration_hash(second)


def test_research_hash_changes_when_economic_assumption_changes() -> None:
    first = load_config("configs/base.yaml", environment={})
    second = load_config(
        "configs/base.yaml",
        environment={},
        overrides={"execution": {"commission_bps": "11"}},
    )
    assert research_configuration_hash(first) != research_configuration_hash(second)


def test_research_hash_ignores_logging_and_paths() -> None:
    first = load_config("configs/base.yaml", environment={})
    second = load_config(
        "configs/base.yaml",
        environment={},
        overrides={
            "logging": {"level": "DEBUG"},
            "paths": {"project_root": "/tmp/another-project"},
        },
    )
    assert research_configuration_hash(first) == research_configuration_hash(second)
    assert configuration_hash(first) != configuration_hash(second)
