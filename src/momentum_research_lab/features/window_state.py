"""Snapshot-safe feature window state built on Stage 4 operators and buffers."""

from __future__ import annotations

import json
import math
from collections import deque
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from momentum_research_lab.computation.base import BaseOperator
from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer, RingBufferSnapshot
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.base import FeatureStateSnapshot


@dataclass(slots=True)
class OperatorWindowState:
    """Stage 4 operator plus aligned source availability and record lineage."""

    operator: BaseOperator
    window_size: int
    available_at_ns: deque[int]
    source_record_ids: deque[str]

    def __post_init__(self) -> None:
        if self.window_size <= 0:
            raise ValueError("window_size must be positive")
        operator_window = getattr(self.operator, "window_size", None)
        if operator_window is not None and operator_window != self.window_size:
            raise ValueError("operator window size must match feature window size")
        if self.available_at_ns.maxlen != self.window_size:
            raise ValueError("availability history capacity must match window size")
        if self.source_record_ids.maxlen != self.window_size:
            raise ValueError("source lineage capacity must match window size")
        if len(self.available_at_ns) != len(self.source_record_ids):
            raise ValueError("availability and source lineage histories must align")
        if any(value < 0 for value in self.available_at_ns):
            raise ValueError("availability timestamps must be nonnegative")
        if any(not value for value in self.source_record_ids):
            raise ValueError("source record IDs must be nonempty")

    def append_lineage(self, available_at_ns: TimestampNs, source_record_id: str) -> None:
        self.available_at_ns.append(available_at_ns.value)
        self.source_record_ids.append(source_record_id)

    @property
    def latest_availability(self) -> TimestampNs | None:
        return None if not self.available_at_ns else TimestampNs(max(self.available_at_ns))

    def snapshot(self) -> FeatureStateSnapshot:
        return FeatureStateSnapshot(
            schema_version=1,
            operator_snapshots=(self.operator.snapshot(),),
            scalar_state=(
                ("window_size", self.window_size),
                (
                    "available_at_ns_json",
                    json.dumps(list(self.available_at_ns), separators=(",", ":")),
                ),
                (
                    "source_record_ids_json",
                    json.dumps(list(self.source_record_ids), separators=(",", ":")),
                ),
            ),
        )

    @classmethod
    def restore(
        cls, snapshot: FeatureStateSnapshot, operator_type: type[BaseOperator]
    ) -> OperatorWindowState:
        if len(snapshot.operator_snapshots) != 1:
            raise ValueError("operator window snapshot must contain exactly one operator")
        operator = operator_type.from_snapshot(snapshot.operator_snapshots[0])
        values = dict(snapshot.scalar_state)
        size = values.get("window_size")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError("operator window snapshot has an invalid window size")
        availability_json = values.get("available_at_ns_json")
        record_ids_json = values.get("source_record_ids_json")
        if not isinstance(availability_json, str) or not isinstance(record_ids_json, str):
            raise ValueError("operator window snapshot is missing lineage state")
        availability = json.loads(availability_json)
        record_ids = json.loads(record_ids_json)
        if not isinstance(availability, list) or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in availability
        ):
            raise ValueError("operator window availability snapshot is invalid")
        if not isinstance(record_ids, list) or any(
            not isinstance(value, str) or not value for value in record_ids
        ):
            raise ValueError("operator window source lineage snapshot is invalid")
        return cls(
            operator=operator,
            window_size=size,
            available_at_ns=deque(availability, maxlen=size),
            source_record_ids=deque(record_ids, maxlen=size),
        )


@dataclass(slots=True)
class PriceWindowState:
    """Exact-size close/high history for direct price-return and extrema features."""

    buffer: RingBuffer
    available_at_ns: deque[int]
    source_record_ids: deque[str]
    decimal_values: deque[str]

    def __post_init__(self) -> None:
        capacity = self.buffer.capacity
        if any(
            item.maxlen != capacity
            for item in (self.available_at_ns, self.source_record_ids, self.decimal_values)
        ):
            raise ValueError("price window history capacities must match ring buffer")
        lengths = (
            len(self.buffer),
            len(self.available_at_ns),
            len(self.source_record_ids),
            len(self.decimal_values),
        )
        if len(set(lengths)) != 1:
            raise ValueError("price window histories must be aligned")
        if any(value < 0 for value in self.available_at_ns):
            raise ValueError("price window availability timestamps must be nonnegative")
        if any(not value for value in self.source_record_ids):
            raise ValueError("price window source record IDs must be nonempty")
        if any(not math.isfinite(value) or value <= 0 for value in self.buffer.to_tuple()):
            raise ValueError("price window float64 values must be positive and finite")
        if any(
            not Decimal(value).is_finite() or Decimal(value) <= 0 for value in self.decimal_values
        ):
            raise ValueError("price window Decimal values must be positive and finite")

    def append(
        self,
        value: float,
        decimal_value: str,
        available_at_ns: TimestampNs,
        observation_ts_ns: TimestampNs,
        source_record_id: str,
    ) -> None:
        self.buffer.append(value, observation_ts_ns.value)
        self.decimal_values.append(decimal_value)
        self.available_at_ns.append(available_at_ns.value)
        self.source_record_ids.append(source_record_id)

    @property
    def latest_availability(self) -> TimestampNs | None:
        return None if not self.available_at_ns else TimestampNs(max(self.available_at_ns))

    def snapshot(self) -> FeatureStateSnapshot:
        ring = self.buffer.snapshot()
        operator = OperatorSnapshot.create(
            operator_type="ring_buffer",
            operator_version="1.0.0",
            parameters={"capacity": ring.capacity},
            state={
                "schema_version": ring.schema_version,
                "values": list(ring.values),
                "timestamps_ns": list(ring.timestamps_ns),
            },
        )
        return FeatureStateSnapshot(
            schema_version=1,
            operator_snapshots=(operator,),
            scalar_state=(
                (
                    "decimal_values_json",
                    json.dumps(list(self.decimal_values), separators=(",", ":")),
                ),
                (
                    "available_at_ns_json",
                    json.dumps(list(self.available_at_ns), separators=(",", ":")),
                ),
                (
                    "source_record_ids_json",
                    json.dumps(list(self.source_record_ids), separators=(",", ":")),
                ),
            ),
        )

    @classmethod
    def restore(cls, snapshot: FeatureStateSnapshot) -> PriceWindowState:
        if len(snapshot.operator_snapshots) != 1:
            raise ValueError("price window snapshot must contain one ring buffer")
        operator = snapshot.operator_snapshots[0]
        if (
            operator.operator_type != "ring_buffer"
            or operator.operator_version != "1.0.0"
            or set(operator.state) != {"schema_version", "values", "timestamps_ns"}
        ):
            raise ValueError("incompatible price window ring-buffer snapshot")
        capacity = dict(operator.parameters).get("capacity")
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity <= 0:
            raise ValueError("price window snapshot has invalid capacity")
        ring = RingBuffer.from_snapshot(
            RingBufferSnapshot(
                schema_version=int(operator.state["schema_version"]),
                capacity=capacity,
                values=tuple(float(value) for value in operator.state["values"]),
                timestamps_ns=tuple(operator.state["timestamps_ns"]),
            )
        )
        values = dict(snapshot.scalar_state)
        decoded: dict[str, list[Any]] = {}
        for key in ("decimal_values_json", "available_at_ns_json", "source_record_ids_json"):
            encoded = values.get(key)
            if not isinstance(encoded, str):
                raise ValueError(f"price window snapshot is missing {key}")
            item = json.loads(encoded)
            if not isinstance(item, list):
                raise ValueError(f"price window snapshot {key} must be a list")
            decoded[key] = item
        availability = decoded["available_at_ns_json"]
        record_ids = decoded["source_record_ids_json"]
        decimal_values = decoded["decimal_values_json"]
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0
            for value in availability
        ):
            raise ValueError("price window availability values must be nonnegative integers")
        if any(not isinstance(value, str) or not value for value in record_ids):
            raise ValueError("price window source record IDs must be nonempty strings")
        if any(not isinstance(value, str) for value in decimal_values):
            raise ValueError("price window Decimal values must be serialized strings")
        return cls(
            ring,
            deque(availability, maxlen=capacity),
            deque(record_ids, maxlen=capacity),
            deque(decimal_values, maxlen=capacity),
        )
