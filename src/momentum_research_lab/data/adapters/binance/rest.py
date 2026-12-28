"""Bounded public REST client and paginated Binance Spot daily-kline adapter."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from threading import BoundedSemaphore
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

from momentum_research_lab.data.adapters.base import (
    AdapterFetchResult,
    HistoricalBarsRequest,
    RawSourceResponse,
)
from momentum_research_lab.data.adapters.binance.kline_mapping import (
    KlineMappingError,
    map_kline_rows,
)
from momentum_research_lab.data.adapters.rate_limits import RateLimitTracker, RetryPolicy
from momentum_research_lab.domain.identifiers import SourceId, VenueId
from momentum_research_lab.infrastructure.clock import Clock, SystemClock
from momentum_research_lab.infrastructure.hashing import sha256_bytes

SPOT_REST_DOC_COMMIT = "0bdd70b9b4dc52631819a1cb57be5949602e0770"
MARKET_DATA_ONLY_DOC_COMMIT = "0bdd70b9b4dc52631819a1cb57be5949602e0770"
ADAPTER_VERSION = "1.0.0"
_ALLOWED_HOSTS = frozenset({"data-api.binance.vision", "data.binance.vision"})
_RETRYABLE_STATUS = frozenset({418, 429, 500, 502, 503, 504})


@dataclass(frozen=True, slots=True)
class HttpResponse:
    status_code: int
    headers: Mapping[str, str]
    body: bytes


class HttpTransport(Protocol):
    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        max_response_bytes: int | None = None,
    ) -> HttpResponse:
        """Perform one bounded HTTP GET."""


class UrllibTransport:
    """Standard-library transport with a hard response-size bound."""

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        max_response_bytes: int | None = None,
    ) -> HttpResponse:
        request = Request(url, headers=dict(headers), method="GET")
        try:
            with urlopen(request, timeout=timeout) as response:
                body = response.read(
                    max_response_bytes + 1 if max_response_bytes is not None else -1
                )
                if max_response_bytes is not None and len(body) > max_response_bytes:
                    raise ResponseTooLargeError(
                        "HTTP response exceeded configured byte limit"
                    )
                return HttpResponse(
                    response.status,
                    dict(response.headers.items()),
                    body,
                )
        except HTTPError as exc:
            body = exc.read(
                max_response_bytes + 1 if max_response_bytes is not None else -1
            )
            if max_response_bytes is not None and len(body) > max_response_bytes:
                raise ResponseTooLargeError(
                    "HTTP error response exceeded configured byte limit"
                ) from exc
            return HttpResponse(exc.code, dict(exc.headers.items()), body)
        except URLError as exc:
            raise TransportError("Binance public data request failed") from exc


class TransportError(RuntimeError):
    """Network transport failure eligible for bounded retry."""


class ResponseTooLargeError(TransportError):
    """Response exceeded its explicit configured maximum size."""


class BinanceHTTPError(RuntimeError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class BinanceRestClient:
    """Unauthenticated GET-only client with bounded retries and weight tracking."""

    def __init__(
        self,
        *,
        base_url: str = "https://data-api.binance.vision",
        transport: HttpTransport | None = None,
        retry_policy: RetryPolicy | None = None,
        max_concurrent_requests: int = 1,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if urlsplit(base_url).scheme != "https":
            raise ValueError("Binance REST base URL must use HTTPS")
        if urlsplit(base_url).hostname not in _ALLOWED_HOSTS:
            raise ValueError("unsupported Binance public market-data host")
        if max_concurrent_requests < 1:
            raise ValueError("max_concurrent_requests must be positive")
        self.base_url = base_url.rstrip("/")
        self.transport = transport or UrllibTransport()
        self.retry_policy = retry_policy or RetryPolicy()
        self.rate_limits = RateLimitTracker()
        self._semaphore = BoundedSemaphore(max_concurrent_requests)
        self._sleep = sleep

    def get(
        self,
        path_or_url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        max_response_bytes: int | None = 16 * 1024 * 1024,
        allow_statuses: frozenset[int] = frozenset(),
        request_weight: int = 0,
    ) -> HttpResponse:
        self.rate_limits.assert_capacity(request_weight)
        url = self.build_url(path_or_url, params)
        request_headers = {"Accept": "application/json", **(headers or {})}
        for attempt in range(1, self.retry_policy.max_attempts + 1):
            try:
                with self._semaphore:
                    response = self.transport.get(
                        url,
                        headers=request_headers,
                        timeout=self.retry_policy.request_timeout_seconds,
                        max_response_bytes=max_response_bytes,
                    )
            except ResponseTooLargeError:
                raise
            except (TransportError, TimeoutError, OSError):
                if attempt >= self.retry_policy.max_attempts:
                    raise
                self._sleep(self._backoff(attempt))
                continue

            self.rate_limits.observe(response.headers)
            if 200 <= response.status_code < 300 or response.status_code in allow_statuses:
                return response
            if (
                response.status_code in _RETRYABLE_STATUS
                and attempt < self.retry_policy.max_attempts
            ):
                delay = self.rate_limits.retry_after_seconds(response.headers)
                self._sleep(delay if delay is not None else self._backoff(attempt))
                continue
            raise BinanceHTTPError(
                response.status_code,
                f"Binance public endpoint returned HTTP {response.status_code}",
            )
        raise RuntimeError("unreachable retry state")

    def get_json(
        self,
        path_or_url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        request_weight: int = 0,
    ) -> tuple[object, HttpResponse]:
        response = self.get(
            path_or_url,
            params=params,
            headers=headers,
            request_weight=request_weight,
        )
        try:
            return json.loads(response.body), response
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Binance endpoint returned malformed JSON") from exc

    def build_url(
        self,
        path_or_url: str,
        params: Mapping[str, str | int] | None,
    ) -> str:
        if path_or_url.startswith("https://"):
            url = path_or_url
            if urlsplit(url).hostname not in _ALLOWED_HOSTS:
                raise ValueError("requests are restricted to official Binance public hosts")
        else:
            if not path_or_url.startswith("/"):
                raise ValueError("endpoint path must begin with '/'")
            url = f"{self.base_url}{path_or_url}"
        if params:
            query = urlencode(params)
            url = f"{url}{'&' if '?' in url else '?'}{query}"
        return url

    def _backoff(self, attempt: int) -> float:
        return min(
            self.retry_policy.backoff_base_seconds * (2 ** (attempt - 1)),
            self.retry_policy.backoff_max_seconds,
        )


class BinanceSpotRestAdapter:
    """Read-only Spot /api/v3/klines adapter; returns Stage 3.1 candidates."""

    def __init__(
        self,
        client: BinanceRestClient | None = None,
        *,
        source_id: SourceId | None = None,
        venue_id: VenueId | None = None,
        clock: Clock | None = None,
        page_size: int = 1000,
        max_pages: int = 10_000,
    ) -> None:
        if not 1 <= page_size <= 1000:
            raise ValueError("page_size must be between 1 and the documented maximum 1000")
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        self.client = client or BinanceRestClient()
        self.source_id = source_id or SourceId("binance-spot-rest")
        self.venue_id = venue_id or VenueId("BINANCE_SPOT")
        self.clock = clock or SystemClock()
        self.page_size = page_size
        self.max_pages = max_pages

    def fetch_bars(self, request: HistoricalBarsRequest) -> AdapterFetchResult:
        if request.start_ns.value % 1_000 or request.end_ns.value % 1_000:
            raise ValueError("REST request boundaries must be exact microsecond timestamps")
        start_us = request.start_ns.value // 1_000
        end_us = request.end_ns.value // 1_000
        cursor_us = start_us
        previous_open_us: int | None = None
        candidates = []
        raw_pages: list[RawSourceResponse] = []
        row_number = 1

        for page_index in range(self.max_pages):
            params = {
                "symbol": request.symbol,
                "interval": "1d",
                "startTime": cursor_us,
                "endTime": end_us,
                "timeZone": "0",
                "limit": self.page_size,
            }
            body, response = self.client.get_json(
                "/api/v3/klines",
                params=params,
                headers={"X-MBX-TIME-UNIT": "MICROSECOND"},
                request_weight=2,
            )
            if not isinstance(body, list):
                raise ValueError("Binance klines response must be a JSON array")
            retrieved_at = self.clock.now_ns()
            response_hash = sha256_bytes(response.body)
            raw_pages.append(
                RawSourceResponse(
                    source_url=self.client.build_url("/api/v3/klines", params),
                    request_parameters=tuple(
                        sorted((key, str(value)) for key, value in params.items())
                    ),
                    http_status=response.status_code,
                    retrieved_at_ns=retrieved_at,
                    response_sha256=response_hash,
                    response_headers=tuple(
                        sorted(
                            (key, value)
                            for key, value in response.headers.items()
                            if key.lower().startswith("x-mbx-")
                        )
                    ),
                    body=response.body,
                )
            )
            rows: Sequence[Sequence[object]] = body
            if not rows:
                break
            page_candidates = map_kline_rows(
                rows,
                request=request,
                source_id=self.source_id,
                venue_id=self.venue_id,
                response_body=response.body,
                page_index=page_index,
                first_source_row=row_number,
            )
            row_number += len(rows)
            page_open_times: list[int] = []
            for row in rows:
                if not isinstance(row, (list, tuple)) or len(row) != 12:
                    raise KlineMappingError("kline response contains an invalid row shape")
                try:
                    page_open_times.append(int(str(row[0])))
                except ValueError as exc:
                    raise KlineMappingError("kline open time must be an integer") from exc
            if any(
                right <= left
                for left, right in zip(page_open_times, page_open_times[1:], strict=False)
            ):
                raise KlineMappingError("kline page is not strictly chronological")

            for candidate in page_candidates:
                open_us = candidate.bar_start_ns.value // 1_000
                if previous_open_us is not None and open_us <= previous_open_us:
                    raise KlineMappingError("pagination returned overlapping or unordered bars")
                previous_open_us = open_us
                if candidate.close_time_ns is not None:
                    exclusive_end_ns = candidate.close_time_ns.value + 1_000
                    if exclusive_end_ns <= retrieved_at.value:
                        candidates.append(candidate)

            last_open_us = page_open_times[-1]
            if len(rows) < self.page_size or last_open_us >= end_us:
                break
            next_cursor_us = last_open_us + 1
            if next_cursor_us <= cursor_us:
                raise KlineMappingError("pagination failed to advance")
            cursor_us = next_cursor_us
        else:
            raise RuntimeError("Binance kline pagination exceeded max_pages")

        return AdapterFetchResult(
            candidates=tuple(candidates),
            raw_responses=tuple(raw_pages),
            source_documentation_commit=SPOT_REST_DOC_COMMIT,
            adapter_version=ADAPTER_VERSION,
        )
