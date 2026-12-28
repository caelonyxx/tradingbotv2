"""Venue-neutral read-only historical market-data adapter contracts."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Protocol

from momentum_research_lab.data.ingestion.records import ParsedBarCandidate
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class HistoricalBarsRequest:
    symbol: str
    instrument_id: InstrumentId
    start_ns: TimestampNs
    end_ns: TimestampNs
    interval: MarketDataInterval = MarketDataInterval.ONE_DAY

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z0-9]{3,20}", self.symbol):
            raise ValueError("symbol must be an explicit uppercase exchange symbol")
        if self.interval is not MarketDataInterval.ONE_DAY:
            raise ValueError("initial Binance Spot adapter supports only UTC daily bars")
        if self.end_ns.value < self.start_ns.value:
            raise ValueError("end_ns must not precede start_ns")


@dataclass(frozen=True, slots=True)
class RawSourceResponse:
    source_url: str
    request_parameters: tuple[tuple[str, str], ...]
    http_status: int
    retrieved_at_ns: TimestampNs
    response_sha256: str
    response_headers: tuple[tuple[str, str], ...]
    body: bytes

    def __post_init__(self) -> None:
        if self.http_status < 200 or self.http_status >= 300:
            raise ValueError("raw source response must have a successful HTTP status")
        if (
            len(self.response_sha256) != 64
            or self.response_sha256 != hashlib.sha256(self.body).hexdigest()
        ):
            raise ValueError("response_sha256 must match the exact response body")
        if not self.source_url:
            raise ValueError("source_url must be nonempty")


@dataclass(frozen=True, slots=True)
class AdapterFetchResult:
    candidates: tuple[ParsedBarCandidate, ...]
    raw_responses: tuple[RawSourceResponse, ...]
    source_documentation_commit: str
    adapter_version: str

    @property
    def raw_response_count(self) -> int:
        return len(self.raw_responses)


class MarketDataAdapter(Protocol):
    """Read-only adapter contract consumed by the ingestion/quality pipeline."""

    def fetch_bars(self, request: HistoricalBarsRequest) -> AdapterFetchResult:
        """Fetch a bounded range of source bars as parsed candidates."""
