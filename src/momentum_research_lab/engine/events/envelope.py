"""Engine-facing import path for the canonical domain event envelope."""

from momentum_research_lab.domain.events import EventEnvelope, EventTimestampBasis

__all__ = ["EventEnvelope", "EventTimestampBasis"]
