"""Structured strategy contract and input errors."""


class StrategyValidationError(ValueError):
    """Base error for invalid strategy definitions or contexts."""


class StrategyInputError(StrategyValidationError):
    """A required feature result or exact decision input is absent or invalid."""


class StrategyCompatibilityError(StrategyValidationError):
    """The strategy is incompatible with the instrument or evaluation context."""
