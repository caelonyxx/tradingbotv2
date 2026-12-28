"""Safe YAML loading and deterministic configuration precedence."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode

from momentum_research_lab.config.models import AppConfig
from momentum_research_lab.config.validation import validate_config


class ConfigurationLoadError(ValueError):
    """Raised when configuration files or override sources are invalid."""


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: _UniqueKeySafeLoader, node: MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "unhashable mapping key",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigurationLoadError(f"cannot read configuration file {path}: {exc}") from exc
    try:
        value = yaml.load(raw, Loader=_UniqueKeySafeLoader)
    except yaml.YAMLError as exc:
        raise ConfigurationLoadError(f"invalid YAML in {path}: {exc}") from exc
    if value is None:
        raise ConfigurationLoadError(f"configuration file is empty: {path}")
    if not isinstance(value, dict):
        raise ConfigurationLoadError(f"configuration root must be a mapping: {path}")
    return value


def _deep_merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    """Merge mappings recursively; scalars and sequences replace earlier values."""
    result = dict(base)
    for key, value in overlay.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, Mapping):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


_ENV_FIELDS: dict[str, tuple[str, ...]] = {
    "MRL_APPLICATION__ENVIRONMENT": ("application", "environment"),
    "MRL_PATHS__PROJECT_ROOT": ("paths", "project_root"),
    "MRL_PATHS__DATA_ROOT": ("paths", "data_root"),
    "MRL_PATHS__DATASET_ROOT": ("paths", "dataset_root"),
    "MRL_PATHS__EXPERIMENT_ROOT": ("paths", "experiment_root"),
    "MRL_PATHS__LOG_ROOT": ("paths", "log_root"),
    "MRL_PATHS__CACHE_ROOT": ("paths", "cache_root"),
    "MRL_LOGGING__LEVEL": ("logging", "level"),
    "MRL_LOGGING__FORMAT": ("logging", "format"),
    "MRL_REPRODUCIBILITY__RANDOM_SEED": ("reproducibility", "random_seed"),
    "MRL_REPRODUCIBILITY__DETERMINISTIC_MODE": ("reproducibility", "deterministic_mode"),
    "MRL_PORTFOLIO__INITIAL_CAPITAL": ("portfolio", "initial_capital"),
    "MRL_EXECUTION__COMMISSION_BPS": ("execution", "commission_bps"),
    "MRL_EXECUTION__SLIPPAGE_BPS": ("execution", "slippage_bps"),
}
_ENV_TYPES: dict[str, type] = {
    "MRL_REPRODUCIBILITY__RANDOM_SEED": int,
    "MRL_REPRODUCIBILITY__DETERMINISTIC_MODE": bool,
}


def _parse_env_value(name: str, raw: str) -> Any:
    parser = _ENV_TYPES.get(name)
    if parser is bool:
        normalized = raw.strip().lower()
        if normalized not in {"true", "false"}:
            raise ConfigurationLoadError(f"{name} must be 'true' or 'false'")
        return normalized == "true"
    if parser is int:
        try:
            return int(raw)
        except ValueError as exc:
            raise ConfigurationLoadError(f"{name} must be an integer") from exc
    return raw


def _environment_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    for name, raw in environ.items():
        if not name.startswith("MRL_"):
            continue
        path = _ENV_FIELDS.get(name)
        if path is None:
            raise ConfigurationLoadError(f"unapproved configuration environment variable: {name}")
        target = overrides
        for component in path[:-1]:
            target = target.setdefault(component, {})
        target[path[-1]] = _parse_env_value(name, raw)
    return overrides


def load_config(
    base_path: str | Path,
    profile_path: str | Path | None = None,
    *,
    environment: Mapping[str, str] | None = None,
    overrides: Mapping[str, Any] | None = None,
) -> AppConfig:
    """Load, merge and validate configuration.

    Precedence (low to high): model defaults, base YAML, profile YAML,
    allowlisted MRL_* environment variables, explicit programmatic overrides.
    Nested mappings merge recursively; sequences and scalar values replace.
    All validation occurs once on the final merged mapping.
    """
    merged = _read_yaml(Path(base_path))
    if profile_path is not None:
        merged = _deep_merge(merged, _read_yaml(Path(profile_path)))
    env = os.environ if environment is None else environment
    merged = _deep_merge(merged, _environment_overrides(env))
    if overrides is not None:
        merged = _deep_merge(merged, overrides)
    try:
        return validate_config(merged)
    except (ValueError, TypeError) as exc:
        raise ConfigurationLoadError(f"configuration validation failed: {exc}") from exc
