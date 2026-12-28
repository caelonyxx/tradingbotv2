"""Configuration validation entry points."""

from pydantic import ValidationError

from momentum_research_lab.config.models import AppConfig


def validate_config(data: object) -> AppConfig:
    """Validate a complete configuration mapping and return an immutable model."""
    if not isinstance(data, dict):
        raise TypeError("configuration root must be a mapping")
    return AppConfig.model_validate(data)


__all__ = ["ValidationError", "validate_config"]
