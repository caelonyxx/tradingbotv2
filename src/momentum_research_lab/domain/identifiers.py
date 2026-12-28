"""Validated, strongly distinguishable identifiers."""

from __future__ import annotations

import re


class Identifier(str):
    """Base class for stable ASCII identifiers (not display symbols)."""

    max_length = 128
    pattern = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

    def __new__(cls, value: str) -> Identifier:
        if not isinstance(value, str):
            raise TypeError(f"{cls.__name__} must be a string")
        normalized = value.strip()
        if (
            not normalized
            or len(normalized) > cls.max_length
            or not cls.pattern.fullmatch(normalized)
        ):
            raise ValueError(
                f"invalid {cls.__name__}: expected 1-{cls.max_length} allowed ASCII characters"
            )
        return str.__new__(cls, normalized)


class InstrumentId(Identifier):
    """Canonical instrument identity; never a venue ticker."""


class VenueId(Identifier):
    """Stable venue identifier."""


class StrategyId(Identifier):
    """Stable strategy identifier."""


class ExperimentId(Identifier):
    """Stable experiment identifier."""


class DatasetId(Identifier):
    """Stable dataset identifier."""


class DatasetRevisionId(Identifier):
    """Immutable dataset revision identifier."""


class RunId(Identifier):
    """Unique execution run identifier."""


class EventId(Identifier):
    """Unique event identifier."""


class OrderId(Identifier):
    """Unique order identifier."""


class FillId(Identifier):
    """Unique fill identifier."""


class SourceId(Identifier):
    """Stable source identifier."""
