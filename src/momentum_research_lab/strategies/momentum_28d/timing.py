"""Availability-aware UTC daily execution eligibility."""

from momentum_research_lab.domain.primitives import TimestampNs

DAY_NS = 86_400_000_000_000


def next_daily_open_at_or_after(decision_available_at_ns: TimestampNs) -> TimestampNs:
    """Return the first UTC daily open boundary not earlier than decision availability.

    Equality is intentional: Stage 1's phase ordering requires a same-instant
    decision to be processed before the corresponding BAR_OPEN event.
    """
    value = decision_available_at_ns.value
    quotient, remainder = divmod(value, DAY_NS)
    boundary = quotient * DAY_NS if remainder == 0 else (quotient + 1) * DAY_NS
    return TimestampNs(boundary)
