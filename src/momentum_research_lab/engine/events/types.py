"""Engine-facing aliases for canonical domain event phase and timestamp provenance."""

from momentum_research_lab.domain.enums import EventPhase, TimestampBasis
from momentum_research_lab.domain.events import EventTimestampBasis

__all__ = ["EventPhase", "EventTimestampBasis", "TimestampBasis"]
