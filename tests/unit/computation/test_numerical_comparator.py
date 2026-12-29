"""Tests for reusable binary64 numerical parity comparisons."""

import math

import pytest

from momentum_research_lab.computation.comparator import (
    NumericalTolerance,
    compare_float64,
)


def test_comparator_relative_and_absolute_tolerance() -> None:
    assert compare_float64(100.0, 100.0 + 1e-11).equivalent
    assert compare_float64(0.0, 5e-15).equivalent
    assert not compare_float64(0.0, 5e-12).equivalent


def test_comparator_reports_error_components() -> None:
    result = compare_float64(2.0, 2.1, NumericalTolerance(0.1, 0.0, 1e-15))
    assert result.absolute_error == pytest.approx(0.1)
    assert result.relative_error == pytest.approx(0.1 / 2.1)
    assert result.allowed_error == pytest.approx(0.21)
    assert result.equivalent


@pytest.mark.parametrize(
    ("reference", "actual"),
    [(math.nan, 1.0), (1.0, math.inf), (-math.inf, -math.inf)],
)
def test_comparator_rejects_nonfinite_values(reference: float, actual: float) -> None:
    result = compare_float64(reference, actual)
    assert not result.equivalent
    assert result.absolute_error is None
    assert result.relative_error is None


@pytest.mark.parametrize(
    "values",
    [(-1.0, 0.0, 1.0), (math.inf, 0.0, 1.0), (0.0, 0.0, 0.0)],
)
def test_tolerance_validation(values: tuple[float, float, float]) -> None:
    if values[0] == 0.0 and values[1] == 0.0:
        with pytest.raises(ValueError):
            NumericalTolerance(*values)
    else:
        with pytest.raises(ValueError):
            NumericalTolerance(*values)
