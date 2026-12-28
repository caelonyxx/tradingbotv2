"""Injectable wall-clock and monotonic-clock abstractions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.domain.primitives import TimestampNs


class Clock(Protocol):
    """Separate event time from elapsed-time measurement."""

    def now_ns(self) -> TimestampNs:
        """Return UTC wall-clock time as epoch nanoseconds."""

    def monotonic_ns(self) -> int:
        """Return a process-local monotonic counter in nanoseconds."""


class SystemClock:
    """Production clock backed by Python's system clocks."""

    __slots__ = ()

    def now_ns(self) -> TimestampNs:
        import time

        return TimestampNs(time.time_ns())

    def monotonic_ns(self) -> int:
        import time

        return time.monotonic_ns()


@dataclass(frozen=True, slots=True)
class FixedClock:
    """Deterministic clock for tests and replay; values never advance."""

    wall_time_ns: TimestampNs
    monotonic_time_ns: int = 0

    def __post_init__(self) -> None:
        if (
            isinstance(self.monotonic_time_ns, bool)
            or not isinstance(self.monotonic_time_ns, int)
            or self.monotonic_time_ns < 0
        ):
            raise ValueError("monotonic_time_ns must be a nonnegative integer")

    def now_ns(self) -> TimestampNs:
        return self.wall_time_ns

    def monotonic_ns(self) -> int:
        return self.monotonic_time_ns
