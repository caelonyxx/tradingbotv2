"""Explicit feature validity states and reasons."""

from dataclasses import dataclass
from enum import StrEnum


class FeatureValidityStatus(StrEnum):
    WARMING_UP = "WARMING_UP"
    VALID = "VALID"
    INVALID_INPUT = "INVALID_INPUT"
    MISSING_OBSERVATION = "MISSING_OBSERVATION"
    STALE_INPUT = "STALE_INPUT"
    DEPENDENCY_INVALID = "DEPENDENCY_INVALID"
    NUMERICALLY_UNSTABLE = "NUMERICALLY_UNSTABLE"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True, slots=True)
class FeatureValidity:
    status: FeatureValidityStatus
    reason_code: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status is FeatureValidityStatus.VALID:
            if self.reason_code is not None or self.reason is not None:
                raise ValueError("valid feature status cannot carry an invalidity reason")
        elif not self.reason_code or not self.reason:
            raise ValueError("invalid feature status requires a reason code and description")

    @property
    def is_valid(self) -> bool:
        return self.status is FeatureValidityStatus.VALID
