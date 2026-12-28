"""Fixed-capacity float64 ring buffer with defensive copy boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from numbers import Real

import numpy as np


@dataclass(frozen=True, slots=True)
class RingBufferSnapshot:
    schema_version: int
    capacity: int
    values: tuple[float, ...]
    timestamps_ns: tuple[int | None, ...]


class RingBuffer:
    """O(1) append, chronological iteration and immutable snapshots."""

    def __init__(self, capacity: int) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("ring-buffer capacity must be a positive integer")
        self.capacity = capacity
        self._values = np.empty(capacity, dtype=np.float64)
        self._timestamps = np.full(capacity, -1, dtype=np.int64)
        self._next = 0
        self._count = 0

    def __len__(self) -> int:
        return self._count

    @property
    def is_full(self) -> bool:
        return self._count == self.capacity

    @property
    def oldest(self) -> float | None:
        if self._count == 0:
            return None
        index = self._next if self.is_full else 0
        return float(self._values[index])

    @property
    def oldest_timestamp_ns(self) -> int | None:
        if self._count == 0:
            return None
        index = self._next if self.is_full else 0
        value = int(self._timestamps[index])
        return None if value < 0 else value

    def append(self, value: float, timestamp_ns: int | None = None) -> float | None:
        if isinstance(value, bool) or not isinstance(value, Real) or not np.isfinite(value):
            raise ValueError("ring-buffer value must be finite")
        if timestamp_ns is not None and (
            isinstance(timestamp_ns, bool) or not isinstance(timestamp_ns, int) or timestamp_ns < 0
        ):
            raise ValueError("timestamp_ns must be a nonnegative integer")
        evicted = float(self._values[self._next]) if self.is_full else None
        self._values[self._next] = np.float64(value)
        self._timestamps[self._next] = -1 if timestamp_ns is None else timestamp_ns
        self._next = (self._next + 1) % self.capacity
        self._count = min(self._count + 1, self.capacity)
        return evicted

    def values(self) -> np.ndarray:
        result = np.array(self._ordered_values(), dtype=np.float64, copy=True)
        result.flags.writeable = False
        return result

    def validity_mask(self) -> np.ndarray:
        """Read-only mask aligned to values(); accepted ring entries are all valid."""
        result = np.ones(self._count, dtype=np.bool_)
        result.flags.writeable = False
        return result

    def timestamps(self) -> tuple[int | None, ...]:
        if self._count == 0:
            return ()
        start = self._next if self.is_full else 0
        indices = [(start + offset) % self.capacity for offset in range(self._count)]
        return tuple(
            None if int(self._timestamps[i]) < 0 else int(self._timestamps[i]) for i in indices
        )

    def to_tuple(self) -> tuple[float, ...]:
        return tuple(self._ordered_values())

    def _ordered_values(self) -> list[float]:
        if self._count == 0:
            return []
        start = self._next if self.is_full else 0
        return [
            float(self._values[(start + offset) % self.capacity]) for offset in range(self._count)
        ]

    def clear(self) -> None:
        self._next = 0
        self._count = 0

    def snapshot(self) -> RingBufferSnapshot:
        return RingBufferSnapshot(
            schema_version=1,
            capacity=self.capacity,
            values=self.to_tuple(),
            timestamps_ns=self.timestamps(),
        )

    @classmethod
    def from_snapshot(cls, snapshot: RingBufferSnapshot) -> RingBuffer:
        if isinstance(snapshot.schema_version, bool) or snapshot.schema_version != 1:
            raise ValueError("unsupported ring-buffer snapshot schema")
        if len(snapshot.values) > snapshot.capacity or len(snapshot.values) != len(
            snapshot.timestamps_ns
        ):
            raise ValueError("invalid ring-buffer snapshot lengths")
        instance = cls(snapshot.capacity)
        for value, timestamp in zip(snapshot.values, snapshot.timestamps_ns, strict=True):
            instance.append(value, timestamp)
        return instance
