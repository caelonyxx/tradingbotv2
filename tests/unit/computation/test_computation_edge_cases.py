"""Adversarial state, validation and snapshot coverage for computation operators."""

from __future__ import annotations

import math
from dataclasses import replace

import pytest

from momentum_research_lab.computation import (
    EmaSeedPolicy,
    EWMACovariance,
    EWMAVariance,
    ExponentialMovingAverage,
    InvalidInputPolicy,
    OperatorSnapshot,
    OperatorStatus,
    RollingCovariance,
    RollingMean,
    RollingMinMax,
    RollingQuantile,
    RollingVariance,
    WelfordAccumulator,
)
from momentum_research_lab.computation.base import BaseOperator, normalize_timestamp
from momentum_research_lab.computation.buffers.time_window import TimeDurationWindowSpec
from momentum_research_lab.infrastructure.errors import SerializationError


def _mutated_snapshot(operator, **state_changes) -> OperatorSnapshot:
    snapshot = operator.snapshot()
    state = dict(snapshot.state)
    state.update(state_changes)
    return OperatorSnapshot.create(
        snapshot.operator_type,
        snapshot.operator_version,
        dict(snapshot.parameters),
        state,
    )


def test_base_operator_abstract_contract_and_timestamp_validation() -> None:
    base = BaseOperator()
    base.reset()
    with pytest.raises(NotImplementedError):
        base.snapshot()
    with pytest.raises(NotImplementedError):
        base.current()
    with pytest.raises(NotImplementedError):
        base._restore_state({})
    assert normalize_timestamp(None) is None
    assert normalize_timestamp(5) == 5
    with pytest.raises(ValueError):
        normalize_timestamp(True)
    with pytest.raises(ValueError):
        normalize_timestamp(-1)


def test_base_operator_snapshot_type_version_and_counter_validation() -> None:
    operator = RollingMean(2)
    snapshot = operator.snapshot()
    with pytest.raises(ValueError, match="type mismatch"):
        RollingMean.from_snapshot(
            OperatorSnapshot.create(
                "different",
                "1.0.0",
                dict(snapshot.parameters),
                dict(snapshot.state),
            )
        )
    wrong_version = OperatorSnapshot.create(
        "rolling_mean", "2.0.0", dict(snapshot.parameters), dict(snapshot.state)
    )
    with pytest.raises(ValueError, match="implementation version"):
        RollingMean.from_snapshot(wrong_version)
    bad_state = dict(snapshot.state)
    bad_state["accepted_count"] = -1
    with pytest.raises(ValueError, match="counters"):
        RollingMean.from_snapshot(
            OperatorSnapshot.create(
                snapshot.operator_type,
                snapshot.operator_version,
                dict(snapshot.parameters),
                bad_state,
            )
        )


def test_pair_input_policies_are_atomic_and_preserve_timestamp_order() -> None:
    skipping = RollingCovariance(2, ddof=0, invalid_policy=InvalidInputPolicy.SKIP_INVALID)
    skipping.update(1.0, 2.0, 10)
    invalid = skipping.update(2.0, math.nan, 11)
    assert invalid.status is OperatorStatus.INVALID_INPUT
    assert skipping.accepted_count == 1
    assert skipping.last_timestamp_ns == 11
    skipping.update(3.0, 6.0, 12)
    assert skipping.current().value == pytest.approx(2.0)

    resetting = RollingCovariance(2, ddof=0, invalid_policy=InvalidInputPolicy.RESET_ON_GAP)
    resetting.update(1.0, 2.0, 10)
    resetting.update(None, 4.0, 11)
    assert resetting.accepted_count == 0
    assert resetting.last_timestamp_ns == 11

    rejecting = RollingCovariance(2)
    rejecting.update(1.0, 2.0, 10)
    with pytest.raises(ValueError):
        rejecting.update(2.0, None, 11)
    assert rejecting.last_timestamp_ns == 10


def test_ring_buffer_oldest_timestamp_for_empty_and_untimestamped_entries() -> None:
    from momentum_research_lab.computation import RingBuffer

    buffer = RingBuffer(2)
    assert buffer.oldest_timestamp_ns is None
    buffer.append(1.0)
    assert buffer.oldest_timestamp_ns is None
    buffer.append(2.0, 22)
    assert buffer.oldest_timestamp_ns is None
    buffer.append(3.0, 33)
    assert buffer.oldest_timestamp_ns == 22


def test_ema_reset_invalid_and_numerically_unstable_paths() -> None:
    operator = ExponentialMovingAverage(
        0.5,
        EmaSeedPolicy.INITIAL_SMA,
        seed_period=2,
        invalid_policy=InvalidInputPolicy.SKIP_INVALID,
    )
    operator.update(2.0)
    assert operator.update(None).status is OperatorStatus.INVALID_INPUT
    operator.update(4.0)
    assert operator.current().value == pytest.approx(3.0)
    operator.reset()
    assert operator.current().status is OperatorStatus.EMPTY
    operator._value = math.inf
    assert operator.current().status is OperatorStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(ValueError):
        ExponentialMovingAverage(0.5, seed_period=2)


def test_ema_restore_rejects_invalid_seed_and_nonfinite_state() -> None:
    operator = ExponentialMovingAverage(0.5, EmaSeedPolicy.INITIAL_SMA, seed_period=2)
    base = operator._base_state()
    with pytest.raises(ValueError, match="oversized seed"):
        operator._restore_state({**base, "seed_values": [1.0, 2.0], "value": None})
    with pytest.raises(ValueError, match="finite"):
        operator._restore_state({**base, "seed_values": [1.0], "value": math.inf})
    first_valid = ExponentialMovingAverage(0.5)
    with pytest.raises(ValueError, match="FIRST_VALID"):
        first_valid._restore_state(
            {**first_valid._base_state(), "seed_values": [1.0], "value": 1.0}
        )


def test_ewma_empty_invalid_reset_overflow_and_snapshot_validation() -> None:
    variance = EWMAVariance(0.5, invalid_policy=InvalidInputPolicy.SKIP_INVALID)
    assert variance.current().status is OperatorStatus.EMPTY
    assert variance.raw_variance is None
    assert variance.update(None).status is OperatorStatus.INVALID_INPUT
    variance.update(2.0)
    variance.reset()
    assert variance.current().status is OperatorStatus.EMPTY
    assert variance.update(1e308).status is OperatorStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(ValueError, match="invalid EWMA variance"):
        variance._restore_state({**variance._base_state(), "mean": 0.0, "variance": -1.0})

    covariance = EWMACovariance(0.5, invalid_policy=InvalidInputPolicy.SKIP_INVALID)
    assert covariance.current().status is OperatorStatus.EMPTY
    assert covariance.update(1.0, None).status is OperatorStatus.INVALID_INPUT
    covariance.update(2.0, 3.0)
    covariance.reset()
    assert covariance.current().status is OperatorStatus.EMPTY
    assert covariance.update(1e308, 1e308).status is OperatorStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(ValueError, match="invalid EWMA covariance"):
        covariance._restore_state(
            {
                **covariance._base_state(),
                "mean_x": 0.0,
                "mean_y": 0.0,
                "covariance": math.inf,
            }
        )


def test_rolling_mean_overflow_and_snapshot_integrity_paths() -> None:
    operator = RollingMean(2)
    operator.update(1e308)
    assert operator.update(1e308).status is OperatorStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(SerializationError):
        operator.snapshot()
    stable = RollingMean(2)
    stable.update(1.0)
    stable.update(2.0)
    with pytest.raises(ValueError, match="buffer snapshot"):
        RollingMean.from_snapshot(_mutated_snapshot(stable, values=(1.0, 2.0, 3.0)))
    with pytest.raises(ValueError, match="accumulator mismatch"):
        RollingMean.from_snapshot(_mutated_snapshot(stable, sum=0.0))


def test_rolling_mean_rejects_invalid_window() -> None:
    with pytest.raises(ValueError):
        RollingMean(0)
    with pytest.raises(ValueError):
        RollingMean(True)


def test_rolling_variance_reset_recompute_singleton_and_snapshot_guards() -> None:
    operator = RollingVariance(1, ddof=0)
    operator.update(2.0)
    assert operator.update(3.0).value == 0.0
    operator.reset()
    operator._recompute()
    operator.update(5.0)
    operator._origin = None
    operator._recompute()
    assert operator._origin == 5.0
    snapshot = operator.snapshot()
    with pytest.raises(ValueError, match="buffer snapshot"):
        RollingVariance.from_snapshot(_mutated_snapshot(operator, values=(1.0, 2.0)))
    with pytest.raises(ValueError, match="requires an origin"):
        RollingVariance.from_snapshot(_mutated_snapshot(operator, origin=None))
    with pytest.raises(ValueError, match="mean mismatch"):
        RollingVariance.from_snapshot(_mutated_snapshot(operator, mean_delta=99.0))
    with pytest.raises(ValueError, match="M2 mismatch"):
        RollingVariance.from_snapshot(_mutated_snapshot(operator, m2=99.0))
    assert snapshot.state["origin"] == 5.0


def test_rolling_variance_rejects_invalid_ddof_and_window() -> None:
    with pytest.raises(ValueError):
        RollingVariance(0)
    with pytest.raises(ValueError):
        RollingVariance(2, ddof=True)
    with pytest.raises(ValueError):
        RollingVariance(1, ddof=1)


def test_rolling_covariance_reset_recompute_singleton_and_origin_guards() -> None:
    operator = RollingCovariance(1, ddof=0)
    operator.update(2.0, 4.0)
    assert operator.update(3.0, 6.0).value == 0.0
    operator.reset()
    operator._recompute()
    operator.update(5.0, 10.0)
    operator._origin_x = operator._origin_y = None
    operator._recompute()
    assert operator._origin_x == 5.0
    snapshot = operator.snapshot()
    with pytest.raises(ValueError, match="buffer snapshot"):
        RollingCovariance.from_snapshot(
            _mutated_snapshot(operator, x_values=(1.0, 2.0), y_values=(2.0, 4.0))
        )
    with pytest.raises(ValueError, match="requires origins"):
        RollingCovariance.from_snapshot(_mutated_snapshot(operator, origin_x=None, origin_y=None))
    with pytest.raises(ValueError, match="x mean mismatch"):
        RollingCovariance.from_snapshot(_mutated_snapshot(operator, mean_x_delta=99.0))
    with pytest.raises(ValueError, match="y mean mismatch"):
        RollingCovariance.from_snapshot(_mutated_snapshot(operator, mean_y_delta=99.0))
    with pytest.raises(ValueError, match="co-moment mismatch"):
        RollingCovariance.from_snapshot(_mutated_snapshot(operator, co_moment=99.0))
    assert snapshot.state["origin_x"] == 5.0


def test_rolling_covariance_origin_corruption_and_overflow_are_explicit() -> None:
    operator = RollingCovariance(2, ddof=0)
    operator.update(1.0, 2.0)
    operator.update(2.0, 4.0)
    operator._origin_x = None
    with pytest.raises(RuntimeError, match="origins missing"):
        operator.update(3.0, 6.0)
    unstable = RollingCovariance(2, ddof=0)
    unstable.update(1e308, 1e308)
    result = unstable.update(-1e308, -1e308)
    assert result.status is OperatorStatus.NUMERICALLY_UNSTABLE


def test_rolling_covariance_rejects_invalid_parameters_and_empty_current() -> None:
    operator = RollingCovariance(2, ddof=0)
    assert operator.current().status is OperatorStatus.EMPTY
    with pytest.raises(ValueError):
        RollingCovariance(0)
    with pytest.raises(ValueError):
        RollingCovariance(2, ddof=True)
    with pytest.raises(ValueError):
        RollingCovariance(1, ddof=1)


def test_rolling_minmax_invalid_policy_and_snapshot_queue_rebuild() -> None:
    operator = RollingMinMax(3, InvalidInputPolicy.SKIP_INVALID)
    assert operator.current().status is OperatorStatus.EMPTY
    operator.update(3.0)
    assert operator.update(math.nan).status is OperatorStatus.INVALID_INPUT
    operator.update(2.0)
    operator.update(1.0)
    restored = RollingMinMax.from_snapshot(operator.snapshot())
    assert restored.current().value == (1.0, 3.0)
    with pytest.raises(ValueError, match="snapshot"):
        RollingMinMax.from_snapshot(_mutated_snapshot(operator, values=(1.0, 2.0, 3.0, 4.0)))
    restored.reset()
    assert restored.current().status is OperatorStatus.EMPTY


def test_rolling_quantile_empty_invalid_reset_and_sorted_index_guard() -> None:
    operator = RollingQuantile(2, 0.5, InvalidInputPolicy.SKIP_INVALID)
    assert operator.current().status is OperatorStatus.EMPTY
    assert operator.update(None).status is OperatorStatus.INVALID_INPUT
    operator.update(1.0)
    operator.update(2.0)
    operator._sorted.clear()
    assert operator.update(3.0).status is OperatorStatus.NUMERICALLY_UNSTABLE
    operator.reset()
    assert operator.current().status is OperatorStatus.EMPTY
    with pytest.raises(ValueError, match="snapshot"):
        RollingQuantile.from_snapshot(_mutated_snapshot(operator, values=(1.0, 2.0, 3.0)))


def test_rolling_quantile_rejects_invalid_window() -> None:
    with pytest.raises(ValueError):
        RollingQuantile(0, 0.5)
    with pytest.raises(ValueError):
        RollingQuantile(True, 0.5)


def test_welford_invalid_ddof_overflow_and_snapshot_guards() -> None:
    operator = WelfordAccumulator(InvalidInputPolicy.SKIP_INVALID)
    assert operator.update(None).status is OperatorStatus.INVALID_INPUT
    operator.update(1.0)
    assert operator.sample_variance is None
    with pytest.raises(ValueError):
        operator.variance(2)
    overflow = WelfordAccumulator()
    overflow.update(1e308)
    assert overflow.update(-1e308).status is OperatorStatus.NUMERICALLY_UNSTABLE
    with pytest.raises(ValueError, match="invalid Welford"):
        operator._restore_state({**operator._base_state(), "mean": math.inf, "m2": 0.0})
    empty = WelfordAccumulator()
    with pytest.raises(ValueError, match="empty Welford"):
        empty._restore_state({**empty._base_state(), "mean": 1.0, "m2": 0.0})


def test_operator_snapshot_rejects_schema_hash_and_shape_corruption() -> None:
    operator = RollingMean(2)
    snapshot = operator.snapshot()
    with pytest.raises(ValueError, match="schema"):
        replace(snapshot, schema_version=2)
    with pytest.raises(ValueError, match="type and version"):
        replace(snapshot, operator_type="")
    with pytest.raises(ValueError, match="parameter hash"):
        replace(snapshot, parameter_sha256="0" * 64)
    with pytest.raises(ValueError, match="state hash"):
        replace(snapshot, state_sha256="0" * 64)
    with pytest.raises(ValueError, match="parameters and state"):
        OperatorSnapshot.from_bytes(
            b'{"schema_version":1,"operator_type":"x","operator_version":"1",'
            b'"parameters":[],"state":{},"parameter_sha256":"'
            + b"0" * 64
            + b'","state_sha256":"'
            + b"0" * 64
            + b'"}'
        )



def test_validity_masks_distinguish_empty_warmup_invalid_and_valid_outputs() -> None:
    from momentum_research_lab.computation import RingBuffer

    buffer = RingBuffer(2)
    assert buffer.validity_mask().tolist() == []
    buffer.append(1.0)
    mask = buffer.validity_mask()
    assert mask.tolist() == [True]
    with pytest.raises(ValueError):
        mask[0] = False

    operator = RollingMean(2, InvalidInputPolicy.SKIP_INVALID)
    assert operator.current().validity_mask is False
    assert operator.update(1.0).validity_mask is False
    assert operator.update(None).validity_mask is False
    assert operator.update(3.0).validity_mask is True


def test_time_duration_window_spec_is_explicit_but_not_yet_executed() -> None:
    spec = TimeDurationWindowSpec(duration_ns=60_000_000_000)
    assert spec.duration_ns == 60_000_000_000
    assert spec.start_inclusive is True
    assert spec.end_inclusive is False
    with pytest.raises(ValueError):
        TimeDurationWindowSpec(duration_ns=0)
    with pytest.raises(ValueError):
        TimeDurationWindowSpec(duration_ns=True)
