"""Direct invariant tests for feature window snapshot structures."""

from collections import deque
from decimal import InvalidOperation

import pytest

from momentum_research_lab.computation.buffers.ring_buffer import RingBuffer
from momentum_research_lab.computation.operators.rolling_mean import RollingMean
from momentum_research_lab.computation.snapshots.operator_snapshot import OperatorSnapshot
from momentum_research_lab.features.base import FeatureStateSnapshot
from momentum_research_lab.features.window_state import OperatorWindowState, PriceWindowState


def test_operator_window_state_rejects_each_alignment_violation() -> None:
    operator = RollingMean(2)
    with pytest.raises(ValueError, match="window_size must be positive"):
        OperatorWindowState(operator, 0, deque(maxlen=0), deque(maxlen=0))
    with pytest.raises(ValueError, match="availability history capacity"):
        OperatorWindowState(operator, 2, deque(maxlen=1), deque(maxlen=2))
    with pytest.raises(ValueError, match="source lineage capacity"):
        OperatorWindowState(operator, 2, deque(maxlen=2), deque(maxlen=1))
    with pytest.raises(ValueError, match="histories must align"):
        OperatorWindowState(
            operator,
            2,
            deque([1], maxlen=2),
            deque([], maxlen=2),
        )
    with pytest.raises(ValueError, match="timestamps must be nonnegative"):
        OperatorWindowState(
            operator,
            2,
            deque([-1], maxlen=2),
            deque(["record"], maxlen=2),
        )
    with pytest.raises(ValueError, match="record IDs must be nonempty"):
        OperatorWindowState(
            operator,
            2,
            deque([1], maxlen=2),
            deque([""], maxlen=2),
        )


@pytest.mark.parametrize(
    ("scalar_state", "message"),
    [
        (
            (
                ("window_size", True),
                ("available_at_ns_json", "[]"),
                ("source_record_ids_json", "[]"),
            ),
            "window size",
        ),
        ((("window_size", 2),), "missing lineage"),
        (
            (
                ("window_size", 2),
                ("available_at_ns_json", "[true]"),
                ("source_record_ids_json", '["r"]'),
            ),
            "availability snapshot",
        ),
        (
            (
                ("window_size", 2),
                ("available_at_ns_json", "[1]"),
                ("source_record_ids_json", '[""]'),
            ),
            "source lineage snapshot",
        ),
    ],
)
def test_operator_window_restore_rejects_malformed_scalar_state(scalar_state, message) -> None:
    snapshot = FeatureStateSnapshot(1, (RollingMean(2).snapshot(),), scalar_state)
    with pytest.raises(ValueError, match=message):
        OperatorWindowState.restore(snapshot, RollingMean)


def test_price_window_state_rejects_capacity_alignment_and_invalid_values() -> None:
    with pytest.raises(ValueError, match="capacities"):
        PriceWindowState(
            RingBuffer(2),
            deque(maxlen=1),
            deque(maxlen=2),
            deque(maxlen=2),
        )
    ring = RingBuffer(2)
    ring.append(100.0, 1)
    with pytest.raises(ValueError, match="timestamps must be nonnegative"):
        PriceWindowState(
            ring,
            deque([-1], maxlen=2),
            deque(["record"], maxlen=2),
            deque(["100"], maxlen=2),
        )
    with pytest.raises(ValueError, match="record IDs must be nonempty"):
        PriceWindowState(
            ring,
            deque([1], maxlen=2),
            deque([""], maxlen=2),
            deque(["100"], maxlen=2),
        )
    zero = RingBuffer(2)
    zero.append(0.0, 1)
    with pytest.raises(ValueError, match="float64 values"):
        PriceWindowState(
            zero,
            deque([1], maxlen=2),
            deque(["record"], maxlen=2),
            deque(["0"], maxlen=2),
        )
    with pytest.raises(InvalidOperation):
        PriceWindowState(
            ring,
            deque([1], maxlen=2),
            deque(["record"], maxlen=2),
            deque(["not-decimal"], maxlen=2),
        )


def test_price_window_restore_rejects_bad_operator_and_encoded_state() -> None:
    bad_operator = OperatorSnapshot.create("wrong", "1.0.0", {}, {})
    with pytest.raises(ValueError, match="incompatible"):
        PriceWindowState.restore(FeatureStateSnapshot(1, (bad_operator,), ()))
    ring_snapshot = OperatorSnapshot.create(
        "ring_buffer",
        "1.0.0",
        {"capacity": 2},
        {"schema_version": 1, "values": [], "timestamps_ns": []},
    )
    with pytest.raises(ValueError, match="missing"):
        PriceWindowState.restore(FeatureStateSnapshot(1, (ring_snapshot,), ()))
    missing_list = FeatureStateSnapshot(
        1,
        (ring_snapshot,),
        (
            ("decimal_values_json", "null"),
            ("available_at_ns_json", "[]"),
            ("source_record_ids_json", "[]"),
        ),
    )
    with pytest.raises(ValueError, match="must be a list"):
        PriceWindowState.restore(missing_list)
    bad_availability = FeatureStateSnapshot(
        1,
        (ring_snapshot,),
        (
            ("decimal_values_json", '["100"]'),
            ("available_at_ns_json", "[true]"),
            ("source_record_ids_json", '["record"]'),
        ),
    )
    with pytest.raises(ValueError, match="nonnegative integers"):
        PriceWindowState.restore(bad_availability)


def test_price_window_restore_rejects_invalid_capacity_record_and_decimal_values() -> None:
    ring_snapshot = OperatorSnapshot.create(
        "ring_buffer",
        "1.0.0",
        {"capacity": 0},
        {"schema_version": 1, "values": [], "timestamps_ns": []},
    )
    with pytest.raises(ValueError, match="invalid capacity"):
        PriceWindowState.restore(FeatureStateSnapshot(1, (ring_snapshot,), ()))
    good_ring = OperatorSnapshot.create(
        "ring_buffer",
        "1.0.0",
        {"capacity": 2},
        {"schema_version": 1, "values": [], "timestamps_ns": []},
    )
    invalid_records = FeatureStateSnapshot(
        1,
        (good_ring,),
        (
            ("decimal_values_json", '["100"]'),
            ("available_at_ns_json", "[1]"),
            ("source_record_ids_json", '[""]'),
        ),
    )
    with pytest.raises(ValueError, match="source record IDs"):
        PriceWindowState.restore(invalid_records)
    invalid_decimals = FeatureStateSnapshot(
        1,
        (good_ring,),
        (
            ("decimal_values_json", "[100]"),
            ("available_at_ns_json", "[1]"),
            ("source_record_ids_json", '["record"]'),
        ),
    )
    with pytest.raises(ValueError, match="Decimal values"):
        PriceWindowState.restore(invalid_decimals)
