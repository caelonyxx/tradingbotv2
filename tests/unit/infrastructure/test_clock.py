from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import FixedClock, SystemClock


def test_fixed_clock_is_deterministic() -> None:
    clock = FixedClock(TimestampNs(123), 456)
    assert clock.now_ns() == TimestampNs(123)
    assert clock.monotonic_ns() == 456


def test_fixed_clock_rejects_negative_monotonic_value() -> None:
    try:
        FixedClock(TimestampNs(123), -1)
    except ValueError as exc:
        assert "nonnegative" in str(exc)
    else:
        raise AssertionError("negative monotonic time was accepted")


def test_system_clock_returns_nonnegative_values() -> None:
    clock = SystemClock()
    assert int(clock.now_ns()) >= 0
    assert clock.monotonic_ns() >= 0
