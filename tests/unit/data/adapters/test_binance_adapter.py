from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from momentum_research_lab.data.adapters.base import HistoricalBarsRequest
from momentum_research_lab.data.adapters.binance.archive import (
    ArchivePeriod,
    ArchiveRequest,
    build_archive_locators,
)
from momentum_research_lab.data.adapters.binance.downloader import (
    ArchiveChecksumMismatch,
    ArchiveDownloader,
)
from momentum_research_lab.data.adapters.binance.exchange_info import ExchangeInfoClient
from momentum_research_lab.data.adapters.binance.kline_mapping import (
    KlineMappingError,
    map_kline_rows,
)
from momentum_research_lab.data.adapters.binance.rest import (
    BinanceHTTPError,
    BinanceRestClient,
    BinanceSpotRestAdapter,
    HttpResponse,
)
from momentum_research_lab.data.adapters.binance.source_manifest import ChecksumStatus
from momentum_research_lab.data.adapters.rate_limits import (
    RateLimitBudgetExceeded,
    RateLimitTracker,
    RetryPolicy,
)
from momentum_research_lab.data.quality.acceptance import DataQualityEngine
from momentum_research_lab.data.quality.reports import AcceptanceStatus
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import FixedClock

DAY = 86_400_000_000_000
DAY_US = DAY // 1_000


class FakeTransport:
    def __init__(self, responses: list[HttpResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, Mapping[str, str], float, int | None]] = []

    def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str],
        timeout: float,
        max_response_bytes: int | None = None,
    ) -> HttpResponse:
        self.calls.append((url, headers, timeout, max_response_bytes))
        if not self.responses:
            raise AssertionError("unexpected HTTP request")
        return self.responses.pop(0)


def response(
    body: bytes,
    status: int = 200,
    headers: Mapping[str, str] | None = None,
) -> HttpResponse:
    return HttpResponse(status, headers or {}, body)


def kline(day_index: int) -> list[object]:
    open_us = day_index * DAY_US
    close_us = (day_index + 1) * DAY_US - 1
    return [
        open_us,
        "10.00000000",
        "12.00000000",
        "9.00000000",
        "11.00000000",
        "100.00000000",
        close_us,
        "1100.00000000",
        5,
        "40.00000000",
        "440.00000000",
        "0",
    ]


def request(start_day: int = 0, end_day: int = 2) -> HistoricalBarsRequest:
    return HistoricalBarsRequest(
        symbol="BTCUSDT",
        instrument_id=InstrumentId("BTCUSDT"),
        start_ns=TimestampNs(start_day * DAY),
        end_ns=TimestampNs(end_day * DAY),
        interval=MarketDataInterval.ONE_DAY,
    )


def test_daily_archive_locator_uses_official_path_and_date_specific_profile() -> None:
    locators = build_archive_locators(
        ArchiveRequest(
            "BTCUSDT",
            "1d",
            date(2024, 12, 31),
            date(2025, 1, 1),
            ArchivePeriod.DAILY,
        )
    )
    assert locators[0].url == (
        "https://data.binance.vision/data/spot/daily/klines/BTCUSDT/1d/BTCUSDT-1d-2024-12-31.zip"
    )
    assert locators[0].checksum_url.endswith(".zip.CHECKSUM")
    assert locators[0].ingestion_profile_name == "binance_spot_kline_ms"
    assert locators[1].ingestion_profile_name == "binance_spot_kline_us"


def test_monthly_archive_locator_enumerates_each_calendar_month() -> None:
    locators = build_archive_locators(
        ArchiveRequest(
            "ETHUSDT",
            "1d",
            date(2024, 12, 15),
            date(2025, 2, 2),
            ArchivePeriod.MONTHLY,
        )
    )
    assert [item.filename for item in locators] == [
        "ETHUSDT-1d-2024-12.zip",
        "ETHUSDT-1d-2025-01.zip",
        "ETHUSDT-1d-2025-02.zip",
    ]


def test_archive_locator_rejects_non_official_host() -> None:
    req = ArchiveRequest("BTCUSDT", "1d", date(2025, 1, 1), date(2025, 1, 1))
    with pytest.raises(ValueError, match="official HTTPS"):
        build_archive_locators(req, base_url="https://example.com")


def test_archive_request_rejects_non_daily_interval() -> None:
    with pytest.raises(ValueError, match="only 1d"):
        ArchiveRequest("BTCUSDT", "1h", date(2025, 1, 1), date(2025, 1, 1))


def test_rest_adapter_paginates_and_preserves_raw_pages() -> None:
    first_body = json.dumps([kline(0), kline(1)]).encode()
    second_body = json.dumps([kline(2)]).encode()
    transport = FakeTransport(
        [
            response(first_body, headers={"X-MBX-USED-WEIGHT-1M": "2"}),
            response(second_body, headers={"X-MBX-USED-WEIGHT-1M": "4"}),
        ]
    )
    client = BinanceRestClient(
        transport=transport,
        retry_policy=RetryPolicy(max_attempts=1),
    )
    adapter = BinanceSpotRestAdapter(
        client,
        clock=FixedClock(TimestampNs(5 * DAY)),
        page_size=2,
    )
    result = adapter.fetch_bars(request())
    assert len(result.candidates) == 3
    assert result.raw_response_count == 2
    assert tuple(page.body for page in result.raw_responses) == (first_body, second_body)
    assert result.candidates[0].open == Decimal("10.00000000")
    assert result.candidates[0].original_timestamp_unit.value == "us"
    assert transport.calls[0][1]["X-MBX-TIME-UNIT"] == "MICROSECOND"
    assert "timeZone=0" in transport.calls[0][0]
    assert "limit=2" in transport.calls[0][0]


def test_rest_adapter_excludes_incomplete_daily_bar() -> None:
    body = json.dumps([kline(0), kline(1)]).encode()
    client = BinanceRestClient(
        transport=FakeTransport([response(body)]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    adapter = BinanceSpotRestAdapter(
        client,
        clock=FixedClock(TimestampNs(DAY + DAY // 2)),
        page_size=2,
    )
    result = adapter.fetch_bars(request(0, 1))
    assert len(result.candidates) == 1
    assert result.candidates[0].bar_start_ns == TimestampNs(0)


def test_rest_adapter_rejects_non_monotonic_page() -> None:
    body = json.dumps([kline(1), kline(0)]).encode()
    client = BinanceRestClient(
        transport=FakeTransport([response(body)]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    adapter = BinanceSpotRestAdapter(client, clock=FixedClock(TimestampNs(5 * DAY)))
    with pytest.raises(KlineMappingError, match="strictly chronological"):
        adapter.fetch_bars(request())


def test_rest_adapter_uses_exact_decimal_values_and_rejects_float_prices() -> None:
    body = b"[]"
    rows = [kline(0)]
    rows[0][1] = 0.1
    with pytest.raises(KlineMappingError, match="exact decimal string"):
        map_kline_rows(
            rows,
            request=request(0, 0),
            source_id=SourceId("binance-spot-rest"),
            venue_id=VenueId("BINANCE_SPOT"),
            response_body=body,
            page_index=0,
            first_source_row=1,
        )


def test_rate_limit_tracker_reserves_configured_headroom() -> None:
    tracker = RateLimitTracker(headroom_fraction=0.2)
    tracker.configure_limits(
        [
            {
                "rateLimitType": "REQUEST_WEIGHT",
                "interval": "MINUTE",
                "intervalNum": 1,
                "limit": 100,
            }
        ]
    )
    tracker.observe({"X-MBX-USED-WEIGHT-1M": "79"})
    tracker.assert_capacity(1)
    with pytest.raises(RateLimitBudgetExceeded):
        tracker.assert_capacity(2)


def test_rest_client_retries_429_using_retry_after() -> None:
    sleeps: list[float] = []
    transport = FakeTransport(
        [
            response(b"busy", 429, {"Retry-After": "3"}),
            response(b"ok"),
        ]
    )
    client = BinanceRestClient(
        transport=transport,
        retry_policy=RetryPolicy(max_attempts=2),
        sleep=sleeps.append,
    )
    assert client.get("/api/v3/ping").body == b"ok"
    assert sleeps == [3.0]


def test_rest_client_does_not_retry_forbidden_responses() -> None:
    transport = FakeTransport([response(b"forbidden", 403)])
    client = BinanceRestClient(
        transport=transport,
        retry_policy=RetryPolicy(max_attempts=3),
        sleep=lambda _: None,
    )
    with pytest.raises(BinanceHTTPError) as exc:
        client.get("/api/v3/ping")
    assert exc.value.status_code == 403
    assert len(transport.calls) == 1


def test_exchange_info_snapshot_preserves_raw_response_and_configures_limits() -> None:
    payload = {
        "rateLimits": [
            {
                "rateLimitType": "REQUEST_WEIGHT",
                "interval": "MINUTE",
                "intervalNum": 1,
                "limit": 100,
            }
        ],
        "symbols": [
            {
                "symbol": "BTCUSDT",
                "status": "TRADING",
                "baseAsset": "BTC",
                "quoteAsset": "USDT",
                "permissions": ["SPOT"],
                "filters": [{"filterType": "PRICE_FILTER", "tickSize": "0.01"}],
                "futureField": {"enabled": True},
            }
        ],
    }
    raw = json.dumps(payload).encode()
    client = BinanceRestClient(
        transport=FakeTransport([response(raw, headers={"X-MBX-USED-WEIGHT-1M": "20"})]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    snapshot = ExchangeInfoClient(
        client,
        clock=FixedClock(TimestampNs(123)),
    ).fetch_symbol("BTCUSDT")
    assert snapshot.status == "TRADING"
    assert snapshot.base_asset == "BTC"
    assert snapshot.raw_response == raw
    assert snapshot.filters_json == ('{"filterType":"PRICE_FILTER","tickSize":"0.01"}',)
    assert snapshot.unknown_fields_json == ('{"futureField":{"enabled":true}}',)
    assert client.rate_limits.used_weight == (("x-mbx-used-weight-1m", 20),)


def test_archive_downloader_verifies_checksum_and_records_profile(tmp_path: Path) -> None:
    archive = b"test-zip-payload"
    digest = hashlib.sha256(archive).hexdigest()
    checksum = f"{digest}  BTCUSDT-1d-2024-12-31.zip\n".encode()
    transport = FakeTransport([response(archive), response(checksum)])
    client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=transport,
        retry_policy=RetryPolicy(max_attempts=1),
    )
    result = ArchiveDownloader(
        client,
        clock=FixedClock(TimestampNs(999)),
    ).download(
        ArchiveRequest(
            "BTCUSDT",
            "1d",
            date(2024, 12, 31),
            date(2024, 12, 31),
        ),
        destination_root=tmp_path,
    )
    manifest = result.manifests[0]
    assert manifest.checksum_status is ChecksumStatus.VERIFIED
    assert manifest.archive_sha256 == digest
    assert manifest.ingestion_profile_name == "binance_spot_kline_ms"
    assert Path(manifest.destination_path).read_bytes() == archive


def test_archive_without_checksum_is_explicitly_unverified(tmp_path: Path) -> None:
    archive = b"archive-without-checksum"
    client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=FakeTransport([response(archive), response(b"", 404)]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    result = ArchiveDownloader(client).download(
        ArchiveRequest(
            "BTCUSDT",
            "1d",
            date(2025, 1, 1),
            date(2025, 1, 1),
        ),
        destination_root=tmp_path,
    )
    assert result.manifests[0].checksum_status is ChecksumStatus.UNVERIFIED
    assert result.manifests[0].ingestion_profile_name == "binance_spot_kline_us"


def test_archive_checksum_mismatch_is_never_stored(tmp_path: Path) -> None:
    client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=FakeTransport(
            [
                response(b"wrong-content"),
                response(f"{'0' * 64}  BTCUSDT-1d-2025-01-01.zip\n".encode()),
            ]
        ),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    with pytest.raises(ArchiveChecksumMismatch):
        ArchiveDownloader(client).download(
            ArchiveRequest(
                "BTCUSDT",
                "1d",
                date(2025, 1, 1),
                date(2025, 1, 1),
            ),
            destination_root=tmp_path,
        )
    assert not list(tmp_path.rglob("*.zip"))


def test_existing_archive_revision_is_not_overwritten(tmp_path: Path) -> None:
    first = b"first-archive"
    second = b"second-archive"
    first_hash = hashlib.sha256(first).hexdigest()
    second_hash = hashlib.sha256(second).hexdigest()
    first_client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=FakeTransport(
            [response(first), response(f"{first_hash}  BTCUSDT-1d-2025-01-01.zip\n".encode())]
        ),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    second_client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=FakeTransport(
            [response(second), response(f"{second_hash}  BTCUSDT-1d-2025-01-01.zip\n".encode())]
        ),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    req = ArchiveRequest("BTCUSDT", "1d", date(2025, 1, 1), date(2025, 1, 1))
    first_result = ArchiveDownloader(first_client).download(req, destination_root=tmp_path)
    second_result = ArchiveDownloader(second_client).download(req, destination_root=tmp_path)
    original_path = Path(first_result.manifests[0].destination_path)
    revised_path = Path(second_result.manifests[0].destination_path)
    assert original_path.read_bytes() == first
    assert revised_path.read_bytes() == second
    assert original_path != revised_path


def test_missing_archive_is_reported_without_fabricating_data(tmp_path: Path) -> None:
    client = BinanceRestClient(
        base_url="https://data.binance.vision",
        transport=FakeTransport([response(b"", 404)]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    result = ArchiveDownloader(client).download(
        ArchiveRequest("BTCUSDT", "1d", date(2025, 1, 1), date(2025, 1, 1)),
        destination_root=tmp_path,
    )
    assert result.manifests == ()
    assert len(result.missing_archive_urls) == 1


def test_rest_candidates_pass_stage_3_2_precision_aware_quality_validation() -> None:
    body = json.dumps([kline(0), kline(1), kline(2)]).encode()
    client = BinanceRestClient(
        transport=FakeTransport([response(body)]),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    adapter = BinanceSpotRestAdapter(
        client,
        clock=FixedClock(TimestampNs(5 * DAY)),
        page_size=3,
    )
    fetched = adapter.fetch_bars(request())
    quality = DataQualityEngine(clock=FixedClock(TimestampNs(5 * DAY))).validate(fetched.candidates)
    assert quality.report.acceptance_status is AcceptanceStatus.ACCEPTED
    assert len(quality.accepted_candidates) == 3
