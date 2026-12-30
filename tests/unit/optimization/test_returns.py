from __future__ import annotations

from math import log

import pytest

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.optimization.returns import (
    PriceObservation,
    ReturnEstimatorConfig,
    estimate_returns,
)

A = InstrumentId("ASSET-A")
REVISION = "a" * 64


def config(*, convention: str = "SIMPLE") -> ReturnEstimatorConfig:
    return ReturnEstimatorConfig(
        TimestampNs(1), TimestampNs(10), TimestampNs(10), convention
    )


def prices() -> tuple[PriceObservation, ...]:
    return (
        PriceObservation(A, 1, TimestampNs(2), TimestampNs(2), 100.0, REVISION),
        PriceObservation(A, 2, TimestampNs(3), TimestampNs(3), 110.0, REVISION),
        PriceObservation(A, 3, TimestampNs(4), TimestampNs(4), 99.0, REVISION),
    )


def test_simple_returns_match_independent_reference() -> None:
    result = estimate_returns(prices(), config())
    assert tuple(item.value for item in result) == pytest.approx((0.1, -0.1))
    assert tuple(item.observed_at for item in result) == (TimestampNs(3), TimestampNs(4))


def test_log_returns_match_independent_reference() -> None:
    result = estimate_returns(prices(), config(convention="LOG"))
    assert tuple(item.value for item in result) == pytest.approx((log(1.1), log(0.9)))


def test_missing_period_is_not_bridged() -> None:
    source = (
        prices()[0],
        PriceObservation(A, 3, TimestampNs(4), TimestampNs(4), 99.0, REVISION),
    )
    assert estimate_returns(source, config()) == ()


def test_future_and_unavailable_prices_are_rejected() -> None:
    future = prices() + (
        PriceObservation(A, 4, TimestampNs(11), TimestampNs(11), 100.0, REVISION),
    )
    with pytest.raises(ValueError, match="future"):
        estimate_returns(future, config())
    unavailable = (
        prices()[0],
        PriceObservation(A, 2, TimestampNs(3), TimestampNs(11), 110.0, REVISION),
    )
    with pytest.raises(ValueError, match="unavailable"):
        estimate_returns(unavailable, config())


def test_duplicate_period_and_timestamp_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate instrument price period"):
        estimate_returns(prices() + (prices()[1],), config())
    duplicate_timestamp = (
        prices()[0],
        PriceObservation(A, 2, TimestampNs(2), TimestampNs(2), 110.0, REVISION),
    )
    with pytest.raises(ValueError, match="duplicate instrument price timestamp"):
        estimate_returns(duplicate_timestamp, config())


def test_invalid_prices_and_revision_ids_are_rejected() -> None:
    with pytest.raises(ValueError, match="finite and positive"):
        PriceObservation(A, 1, TimestampNs(2), TimestampNs(2), 0.0, REVISION)
    with pytest.raises(ValueError, match="SHA-256"):
        PriceObservation(A, 1, TimestampNs(2), TimestampNs(2), 100.0, "invalid")


def test_return_window_excludes_prices_before_window_start() -> None:
    result = estimate_returns(prices(), ReturnEstimatorConfig(
        TimestampNs(4), TimestampNs(10), TimestampNs(10), "SIMPLE"
    ))
    assert tuple(item.observed_at for item in result) == (TimestampNs(4),)
