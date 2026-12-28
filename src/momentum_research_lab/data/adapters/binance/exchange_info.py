"""Current Binance Spot exchangeInfo snapshots; never treated as historical metadata."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from momentum_research_lab.data.adapters.binance.rest import (
    SPOT_REST_DOC_COMMIT,
    BinanceRestClient,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import Clock, SystemClock
from momentum_research_lab.infrastructure.hashing import sha256_bytes


@dataclass(frozen=True, slots=True)
class InstrumentMetadataSnapshot:
    symbol: str
    status: str
    base_asset: str
    quote_asset: str
    permissions: tuple[str, ...]
    filters_json: tuple[str, ...]
    retrieved_at_ns: TimestampNs
    response_sha256: str
    raw_response: bytes
    source_documentation_commit: str
    unknown_fields_json: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.symbol or not self.status or not self.base_asset or not self.quote_asset:
            raise ValueError("exchangeInfo snapshot is missing required symbol metadata")
        if len(self.response_sha256) != 64:
            raise ValueError("response_sha256 must be a SHA-256 digest")


class ExchangeInfoClient:
    """Retrieve public current symbol metadata without inferring historical validity."""

    def __init__(
        self,
        client: BinanceRestClient | None = None,
        *,
        clock: Clock | None = None,
    ) -> None:
        self.client = client or BinanceRestClient()
        self.clock = clock or SystemClock()

    def fetch_symbol(self, symbol: str) -> InstrumentMetadataSnapshot:
        if not re.fullmatch(r"[A-Z0-9]{3,20}", symbol):
            raise ValueError("symbol must be an explicit uppercase alphanumeric exchange symbol")
        payload, response = self.client.get_json(
            "/api/v3/exchangeInfo",
            params={"symbol": symbol},
            request_weight=20,
        )
        if not isinstance(payload, dict):
            raise ValueError("exchangeInfo response must be a JSON object")
        rate_limits = payload.get("rateLimits", [])
        if isinstance(rate_limits, list):
            self.client.rate_limits.configure_limits(rate_limits)
        symbols = payload.get("symbols")
        if not isinstance(symbols, list) or len(symbols) != 1:
            raise ValueError("exchangeInfo did not return exactly one requested symbol")
        record = symbols[0]
        if not isinstance(record, dict) or record.get("symbol") != symbol:
            raise ValueError("exchangeInfo response symbol did not match the request")
        filters = record.get("filters", [])
        if not isinstance(filters, list) or any(not isinstance(item, dict) for item in filters):
            raise ValueError("exchangeInfo filters must be a list of objects")
        permissions = record.get("permissions", [])
        if not isinstance(permissions, list) or any(
            not isinstance(item, str) for item in permissions
        ):
            permissions = []
        known_fields = {
            "symbol",
            "status",
            "baseAsset",
            "quoteAsset",
            "permissions",
            "filters",
            "orderTypes",
            "icebergAllowed",
            "ocoAllowed",
            "quoteOrderQtyMarketAllowed",
            "allowTrailingStop",
            "cancelReplaceAllowed",
            "amendAllowed",
            "pegInstructionsAllowed",
            "defaultSelfTradePreventionMode",
            "allowedSelfTradePreventionModes",
            "isSpotTradingAllowed",
            "isMarginTradingAllowed",
            "permissionsSets",
        }
        unknown_fields = tuple(
            sorted(
                json.dumps({key: record[key]}, sort_keys=True, separators=(",", ":"))
                for key in record
                if key not in known_fields
            )
        )
        return InstrumentMetadataSnapshot(
            symbol=symbol,
            status=str(record.get("status", "")),
            base_asset=str(record.get("baseAsset", "")),
            quote_asset=str(record.get("quoteAsset", "")),
            permissions=tuple(sorted(permissions)),
            filters_json=tuple(
                sorted(json.dumps(item, sort_keys=True, separators=(",", ":")) for item in filters)
            ),
            retrieved_at_ns=self.clock.now_ns(),
            response_sha256=sha256_bytes(response.body),
            raw_response=response.body,
            source_documentation_commit=SPOT_REST_DOC_COMMIT,
            unknown_fields_json=unknown_fields,
        )
