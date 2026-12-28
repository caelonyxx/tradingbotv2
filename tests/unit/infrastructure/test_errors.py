import pytest

from momentum_research_lab.infrastructure.errors import (
    ConfigurationValidationError,
    InfrastructureError,
    ResearchLabError,
)


def test_error_identity_and_context_are_stable() -> None:
    error = ConfigurationValidationError(
        "invalid setting",
        context={"field": "paths.root", "password": "not-for-logs"},
    )
    assert error.code == "MRL-CONFIG-VALIDATION"
    assert error.subsystem == "config"
    assert error.context["field"] == "paths.root"
    assert error.context["password"] == "[REDACTED]"
    assert error.recoverable is False
    with pytest.raises(TypeError):
        error.context["field"] = "mutated"


def test_error_message_redacts_secret_assignments() -> None:
    error = InfrastructureError("request token=abc123 failed")
    assert "abc123" not in str(error)
    assert "token=[REDACTED]" in str(error)


def test_base_error_supports_explicit_recoverability() -> None:
    error = ResearchLabError(
        "temporary failure",
        code="CUSTOM-1",
        subsystem="test",
        recoverable=True,
    )
    assert error.code == "CUSTOM-1"
    assert error.subsystem == "test"
    assert error.recoverable is True
