"""Safe YAML parsing, merging and override tests."""

from pathlib import Path

import pytest

from momentum_research_lab.config.loader import ConfigurationLoadError, load_config


def test_invalid_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("application: [", encoding="utf-8")
    with pytest.raises(ConfigurationLoadError, match="invalid YAML"):
        load_config(path, environment={})


def test_duplicate_yaml_keys_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.yaml"
    path.write_text(
        "application:\n  environment: development\n  environment: research\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationLoadError, match="duplicate key"):
        load_config(path, environment={})


def test_empty_yaml_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "empty.yaml"
    path.write_text("", encoding="utf-8")
    with pytest.raises(ConfigurationLoadError, match="empty"):
        load_config(path, environment={})


def test_environment_override_precedence() -> None:
    config = load_config(
        "configs/base.yaml",
        "configs/profiles/research.yaml",
        environment={"MRL_APPLICATION__ENVIRONMENT": "testing"},
    )
    assert config.application.environment.value == "testing"


def test_programmatic_override_has_highest_precedence() -> None:
    config = load_config(
        "configs/base.yaml",
        "configs/profiles/research.yaml",
        environment={"MRL_APPLICATION__ENVIRONMENT": "testing"},
        overrides={"application": {"environment": "development"}},
    )
    assert config.application.environment.value == "development"


def test_unapproved_environment_variable_is_rejected() -> None:
    with pytest.raises(ConfigurationLoadError, match="unapproved"):
        load_config("configs/base.yaml", environment={"MRL_UNKNOWN__FIELD": "x"})


def test_invalid_boolean_environment_override_is_rejected() -> None:
    with pytest.raises(ConfigurationLoadError, match="true"):
        load_config(
            "configs/base.yaml",
            environment={"MRL_REPRODUCIBILITY__DETERMINISTIC_MODE": "yes"},
        )


def test_future_schema_version_is_rejected() -> None:
    with pytest.raises(ConfigurationLoadError, match="unsupported configuration schema_version"):
        load_config(
            "configs/base.yaml",
            environment={},
            overrides={"application": {"schema_version": 2}},
        )


def test_path_resolution_does_not_create_directories(tmp_path: Path) -> None:
    base = {
        "application": {"environment": "testing"},
        "paths": {
            "project_root": str(tmp_path / "project"),
            "data_root": "data",
            "dataset_root": "data/datasets",
            "experiment_root": "experiments",
            "log_root": "logs",
            "cache_root": ".cache",
        },
    }
    from momentum_research_lab.config.models import AppConfig

    config = AppConfig.model_validate(base)
    resolved = config.paths.resolved()
    assert resolved["data_root"] == (tmp_path / "project" / "data").resolve()
    assert not (tmp_path / "project").exists()


def test_relative_path_escape_is_rejected(tmp_path: Path) -> None:
    from momentum_research_lab.config.models import PathsConfig

    paths = PathsConfig(
        project_root=str(tmp_path / "project"),
        data_root="../outside",
        dataset_root="data/datasets",
        experiment_root="experiments",
        log_root="logs",
        cache_root=".cache",
    )
    with pytest.raises(ValueError, match="escapes"):
        paths.resolved()
