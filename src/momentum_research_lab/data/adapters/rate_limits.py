"""Bounded retry policy and exchangeInfo-driven IP request-weight governance."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from threading import Lock


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int = 3
    request_timeout_seconds: float = 10.0
    backoff_base_seconds: float = 0.5
    backoff_max_seconds: float = 8.0

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        if self.request_timeout_seconds <= 0:
            raise ValueError("request_timeout_seconds must be positive")
        if self.backoff_base_seconds < 0 or self.backoff_max_seconds < 0:
            raise ValueError("backoff values must be nonnegative")
        if self.backoff_max_seconds < self.backoff_base_seconds:
            raise ValueError("backoff_max_seconds must be at least the base")


class RateLimitBudgetExceeded(RuntimeError):
    """A request would consume the configured safety headroom."""


@dataclass(frozen=True, slots=True)
class _WeightLimit:
    header_name: str
    limit: int
    headroom_fraction: float

    @property
    def safe_limit(self) -> int:
        return math.floor(self.limit * (1 - self.headroom_fraction))


class RateLimitTracker:
    """Track server-reported IP weights and enforce a configurable safety margin."""

    _HEADER = re.compile(r"^x-mbx-used-weight-(\d+[smhd])$", re.IGNORECASE)

    def __init__(self, *, headroom_fraction: float = 0.2) -> None:
        if not 0 <= headroom_fraction < 1:
            raise ValueError("headroom_fraction must be in [0, 1)")
        self.headroom_fraction = headroom_fraction
        self._lock = Lock()
        self._used_weight: dict[str, int] = {}
        self._observed_at_ns: dict[str, int] = {}
        self._limits: dict[str, _WeightLimit] = {}

    def configure_limits(self, rate_limits: Sequence[object]) -> None:
        """Read REQUEST_WEIGHT limits from the public exchangeInfo response."""
        limits: dict[str, _WeightLimit] = {}
        for item in rate_limits:
            if not isinstance(item, Mapping):
                continue
            if item.get("rateLimitType") != "REQUEST_WEIGHT":
                continue
            interval = item.get("interval")
            interval_num = item.get("intervalNum")
            limit = item.get("limit")
            if (
                not isinstance(interval, str)
                or isinstance(interval_num, bool)
                or not isinstance(interval_num, int)
                or isinstance(limit, bool)
                or not isinstance(limit, int)
                or interval_num < 1
                or limit < 1
            ):
                continue
            suffix = {"SECOND": "s", "MINUTE": "m", "HOUR": "h", "DAY": "d"}.get(
                interval.upper()
            )
            if suffix is None:
                continue
            header_name = f"x-mbx-used-weight-{interval_num}{suffix}"
            limits[header_name] = _WeightLimit(
                header_name,
                limit,
                self.headroom_fraction,
            )
        with self._lock:
            self._limits = limits

    def assert_capacity(self, request_weight: int) -> None:
        if (
            isinstance(request_weight, bool)
            or not isinstance(request_weight, int)
            or request_weight < 0
        ):
            raise ValueError("request_weight must be a nonnegative integer")
        with self._lock:
            self._refresh_expired_windows(time.monotonic_ns())
            for name, limit in self._limits.items():
                used = self._used_weight.get(name, 0)
                if used + request_weight > limit.safe_limit:
                    raise RateLimitBudgetExceeded(
                        f"request would exceed configured safety headroom for {name}"
                    )

    def observe(self, headers: Mapping[str, str]) -> None:
        updates: dict[str, int] = {}
        for name, value in headers.items():
            normalized = name.lower()
            if self._HEADER.fullmatch(normalized):
                try:
                    amount = int(value)
                except ValueError:
                    continue
                if amount >= 0:
                    updates[normalized] = amount
        if updates:
            observed_at = time.monotonic_ns()
            with self._lock:
                self._used_weight.update(updates)
                self._observed_at_ns.update(
                    {name: observed_at for name in updates}
                )

    @property
    def used_weight(self) -> tuple[tuple[str, int], ...]:
        with self._lock:
            self._refresh_expired_windows(time.monotonic_ns())
            return tuple(sorted(self._used_weight.items()))

    def _refresh_expired_windows(self, now_ns: int) -> None:
        durations = {"s": 1, "m": 60, "h": 3_600, "d": 86_400}
        for name, observed_at in tuple(self._observed_at_ns.items()):
            match = self._HEADER.fullmatch(name)
            if match is None:
                continue
            interval = re.fullmatch(r"(\\d+)([smhd])", match.group(1))
            if interval is None:
                continue
            window_ns = int(interval.group(1)) * durations[interval.group(2)] * 1_000_000_000
            if now_ns - observed_at >= window_ns:
                self._used_weight[name] = 0
                self._observed_at_ns[name] = now_ns

    @staticmethod
    def retry_after_seconds(headers: Mapping[str, str]) -> float | None:
        for name, value in headers.items():
            if name.lower() == "retry-after":
                try:
                    seconds = float(value)
                except ValueError:
                    return None
                return seconds if seconds >= 0 else None
        return None
