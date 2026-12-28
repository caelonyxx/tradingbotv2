from decimal import Decimal

import pytest

from momentum_research_lab.data.instruments.constraints import (
    InstrumentFilterError,
    map_binance_filters,
)
from momentum_research_lab.domain.instruments import InstrumentConstraints
from momentum_research_lab.domain.primitives import Price, Quantity


def test_duplicate_filter_types_are_rejected() -> None:
    filters = (
        '{"filterType":"LOT_SIZE","minQty":"1","maxQty":"10","stepSize":"1"}',
        '{"filterType":"LOT_SIZE","minQty":"2","maxQty":"20","stepSize":"2"}',
    )
    with pytest.raises(InstrumentFilterError, match="duplicate source filter"):
        map_binance_filters(filters)


def test_zero_price_filter_values_are_treated_as_disabled() -> None:
    mapped = map_binance_filters(
        ('{"filterType":"PRICE_FILTER","minPrice":"0","maxPrice":"0","tickSize":"0"}',)
    )
    assert mapped.constraints.tick_size is None
    assert mapped.constraints.minimum_price is None
    assert mapped.constraints.maximum_price is None


def test_non_string_decimal_filter_values_are_rejected() -> None:
    with pytest.raises(InstrumentFilterError, match="decimal string"):
        map_binance_filters(
            ('{"filterType":"PRICE_FILTER","minPrice":1,"maxPrice":"10","tickSize":"1"}',)
        )


def test_invalid_instrument_constraints_are_rejected() -> None:
    with pytest.raises(ValueError, match="quantity_step must be positive"):
        InstrumentConstraints(
            tick_size=Price(Decimal("0.01")),
            quantity_step=Quantity(Decimal("0")),
        )
