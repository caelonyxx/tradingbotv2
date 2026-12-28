"""Validated Binance filter mapping into canonical instrument constraints."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from momentum_research_lab.domain.instruments import InstrumentConstraints
from momentum_research_lab.domain.primitives import Price, Quantity


class InstrumentFilterError(ValueError):
    """A source filter is malformed or internally inconsistent."""


@dataclass(frozen=True, slots=True)
class ConstraintMapping:
    constraints: InstrumentConstraints
    source_filters: tuple[str, ...]
    unknown_source_filters: tuple[str, ...]


def _decimal(value: object, field: str) -> Decimal:
    if not isinstance(value, str):
        raise InstrumentFilterError(f"{field} must be represented by a decimal string")
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise InstrumentFilterError(f"{field} is not a valid decimal") from exc
    if not result.is_finite() or result < 0:
        raise InstrumentFilterError(f"{field} must be finite and nonnegative")
    return result


def _positive_price(value: object, field: str) -> Price | None:
    parsed = _decimal(value, field)
    return Price(parsed) if parsed > 0 else None


def _positive_quantity(value: object, field: str) -> Quantity | None:
    parsed = _decimal(value, field)
    return Quantity(parsed) if parsed > 0 else None


def map_binance_filters(filters_json: tuple[str, ...]) -> ConstraintMapping:
    """Map documented filter fields; preserve all raw filters and unknown types."""
    parsed_filters: list[dict[str, object]] = []
    unknown: list[str] = []
    seen_types: set[str] = set()
    for raw in filters_json:
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InstrumentFilterError("source filter is not valid JSON") from exc
        if not isinstance(value, dict) or not isinstance(value.get("filterType"), str):
            raise InstrumentFilterError("source filter must be an object with filterType")
        filter_type = value["filterType"]
        if filter_type in seen_types:
            raise InstrumentFilterError(f"duplicate source filter type: {filter_type}")
        seen_types.add(filter_type)
        parsed_filters.append(value)
        if filter_type not in {
            "PRICE_FILTER",
            "LOT_SIZE",
            "MARKET_LOT_SIZE",
            "MIN_NOTIONAL",
            "NOTIONAL",
        }:
            unknown.append(raw)

    price_filter = next(
        (item for item in parsed_filters if item["filterType"] == "PRICE_FILTER"), None
    )
    lot_filter = next((item for item in parsed_filters if item["filterType"] == "LOT_SIZE"), None)
    market_lot_filter = next(
        (item for item in parsed_filters if item["filterType"] == "MARKET_LOT_SIZE"), None
    )
    notional_filters = [
        item for item in parsed_filters if item["filterType"] in {"MIN_NOTIONAL", "NOTIONAL"}
    ]

    tick_size = minimum_price = maximum_price = None
    if price_filter is not None:
        tick_size = _positive_price(price_filter.get("tickSize"), "PRICE_FILTER.tickSize")
        minimum_price = _positive_price(price_filter.get("minPrice"), "PRICE_FILTER.minPrice")
        maximum_price = _positive_price(price_filter.get("maxPrice"), "PRICE_FILTER.maxPrice")

    quantity_step = minimum_quantity = maximum_quantity = None
    if lot_filter is not None:
        quantity_step = _positive_quantity(lot_filter.get("stepSize"), "LOT_SIZE.stepSize")
        minimum_quantity = _positive_quantity(lot_filter.get("minQty"), "LOT_SIZE.minQty")
        maximum_quantity = _positive_quantity(lot_filter.get("maxQty"), "LOT_SIZE.maxQty")

    market_quantity_step = market_minimum_quantity = market_maximum_quantity = None
    if market_lot_filter is not None:
        market_quantity_step = _positive_quantity(
            market_lot_filter.get("stepSize"), "MARKET_LOT_SIZE.stepSize"
        )
        market_minimum_quantity = _positive_quantity(
            market_lot_filter.get("minQty"), "MARKET_LOT_SIZE.minQty"
        )
        market_maximum_quantity = _positive_quantity(
            market_lot_filter.get("maxQty"), "MARKET_LOT_SIZE.maxQty"
        )

    minimum_notional_values = [
        _decimal(item["minNotional"], f"{item['filterType']}.minNotional")
        for item in notional_filters
        if "minNotional" in item
    ]
    maximum_notional_values = [
        _decimal(item["maxNotional"], "NOTIONAL.maxNotional")
        for item in notional_filters
        if "maxNotional" in item
    ]
    constraints = InstrumentConstraints(
        tick_size=tick_size,
        quantity_step=quantity_step,
        minimum_quantity=minimum_quantity,
        minimum_notional=max(minimum_notional_values) if minimum_notional_values else None,
        minimum_price=minimum_price,
        maximum_price=maximum_price,
        maximum_quantity=maximum_quantity,
        maximum_notional=min(maximum_notional_values) if maximum_notional_values else None,
        market_quantity_step=market_quantity_step,
        market_minimum_quantity=market_minimum_quantity,
        market_maximum_quantity=market_maximum_quantity,
    )
    return ConstraintMapping(
        constraints=constraints,
        source_filters=filters_json,
        unknown_source_filters=tuple(unknown),
    )
