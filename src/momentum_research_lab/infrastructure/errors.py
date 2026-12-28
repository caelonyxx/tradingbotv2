"""Structured, redacting exception taxonomy for research infrastructure."""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, cast

_SENSITIVE_KEY = re.compile(
    r"(password|passwd|secret|token|credential|api[_-]?key|authorization|private[_-]?key)",
    re.I,
)
_SENSITIVE_TEXT = re.compile(
    r"(?i)(password|passwd|secret|token|api[_-]?key|authorization)\s*([=:])\s*([^\s,;]+)"
)


def _redact_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType(
            {
                str(key): "[REDACTED]" if _SENSITIVE_KEY.search(str(key)) else _redact_value(item)
                for key, item in value.items()
            }
        )
    if isinstance(value, (list, tuple)):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, str):
        return _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return f"<{type(value).__name__}>"


class ResearchLabError(Exception):
    """Base error with stable identity, subsystem and sanitized context."""

    default_code = "MRL-0000"
    default_subsystem = "core"
    default_recoverable = False

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        subsystem: str | None = None,
        context: Mapping[str, Any] | None = None,
        recoverable: bool | None = None,
    ) -> None:
        safe_message = _SENSITIVE_TEXT.sub(r"\1\2[REDACTED]", message)
        super().__init__(safe_message)
        safe_context = cast(Mapping[str, Any], _redact_value(context or {}))
        self.code = code or self.default_code
        self.subsystem = subsystem or self.default_subsystem
        self.context: Mapping[str, Any] = safe_context
        self.recoverable = self.default_recoverable if recoverable is None else recoverable

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(code={self.code!r}, "
            f"subsystem={self.subsystem!r}, message={str(self)!r})"
        )


class ConfigurationError(ResearchLabError):
    default_code = "MRL-CONFIG"
    default_subsystem = "config"


class ConfigurationParseError(ConfigurationError):
    default_code = "MRL-CONFIG-PARSE"


class ConfigurationValidationError(ConfigurationError):
    default_code = "MRL-CONFIG-VALIDATION"


class ConfigurationVersionError(ConfigurationError):
    default_code = "MRL-CONFIG-VERSION"


class DomainValidationError(ResearchLabError):
    default_code = "MRL-DOMAIN"
    default_subsystem = "domain"


class InvalidIdentifierError(DomainValidationError):
    default_code = "MRL-DOMAIN-IDENTIFIER"


class InvalidTimestampError(DomainValidationError):
    default_code = "MRL-DOMAIN-TIMESTAMP"


class InvalidFinancialValueError(DomainValidationError):
    default_code = "MRL-DOMAIN-FINANCIAL"


class SerializationError(ResearchLabError):
    default_code = "MRL-SERIALIZATION"
    default_subsystem = "serialization"


class UnsupportedSchemaVersionError(SerializationError):
    default_code = "MRL-SERIALIZATION-VERSION"


class SerializationCompatibilityError(SerializationError):
    default_code = "MRL-SERIALIZATION-COMPAT"


class InfrastructureError(ResearchLabError):
    default_code = "MRL-INFRA"
    default_subsystem = "infrastructure"
    default_recoverable = True


class PathResolutionError(InfrastructureError):
    default_code = "MRL-INFRA-PATH"


class LoggingConfigurationError(InfrastructureError):
    default_code = "MRL-INFRA-LOGGING"


class InvariantViolation(ResearchLabError):
    default_code = "MRL-INVARIANT"
    default_subsystem = "integrity"


class ReproducibilityError(ResearchLabError):
    default_code = "MRL-REPRODUCIBILITY"
    default_subsystem = "integrity"


class MetadataMismatchError(ResearchLabError):
    default_code = "MRL-METADATA-MISMATCH"
    default_subsystem = "integrity"
