"""Bounded retry policy and observation of Binance IP request-weight headers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from threading import Lock
from typing import Mapping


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


class RateLimitTracker:
    """Retain server-reported IP request weights; never guess exchange limits."""

    _HEADER = re.compile(r"^x-mbx-used-weight-(\d+[smhd])$", re.IGNORECASE)

    def __init__(self) -> None:
        self._lock = Lock()
        self._used_weight: dict[str, int] = {}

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
            with self._lock:
                self._used_weight.update(updates)

    @property
    def used_weight(self) -> tuple[tuple[str, int], ...]:
        with self._lock:
            return tuple(sorted(self._used_weight.items()))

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
