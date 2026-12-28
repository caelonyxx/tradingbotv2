# Stage 3.3 — Binance Spot Public Historical Adapter

**Verification date:** 2026-12-28  
**Upstream repository heads:** `binance/binance-spot-api-docs@0bdd70b9b4dc52631819a1cb57be5949602e0770`; `binance/binance-public-data@65789b9bdaf74e065f9db6540296b148be0eac0a`.

## Scope

This adapter is read-only and limited to Binance Spot daily candles (`1d`). It supports:

- Public REST retrieval through `https://data-api.binance.vision/api/v3/klines`.
- Explicit daily/monthly historical ZIP archive location and download from `https://data.binance.vision`.
- Current `exchangeInfo` snapshots with the raw response retained.
- Explicit timestamp profiles, source hashes, bounded requests, retry/backoff, checksum verification, and immutable archive revisions.

It does not implement private endpoints, API keys, orders, account data, live streams, Futures, Options, Margin, perpetual contracts, automatic symbol-universe discovery, or live execution. No new third-party dependency is required.

## REST contract

The official endpoint is `GET /api/v3/klines`. The adapter sends explicit `symbol`, `interval=1d`, `startTime`, `endTime`, `timeZone=0`, and a page `limit` no greater than 1000. It sends `X-MBX-TIME-UNIT: MICROSECOND`, uses exact integer microseconds for request boundaries, and maps the 12-field response without converting financial values through binary floating point.

- Timestamp role: `BAR_OPEN`.
- Timestamp unit: `UNIX_MICROSECONDS`.
- Close-time convention: `INCLUSIVE`, at the source's declared microsecond precision.
- Prices and volumes: `Decimal`.
- Stable source hash: SHA-256 of the exact response page bytes.
- Raw response: exact body, URL, sorted request parameters, selected response headers, HTTP status, retrieval timestamp and digest are returned in `AdapterFetchResult.raw_responses`.
- Pagination: chronological open times, cursor advances to the previous open time plus one microsecond, overlapping or unordered pages fail closed.
- Incomplete daily bars: excluded by default using the declared inclusive close timestamp and injected clock.
- Endpoint request weight: 2. The client observes `X-MBX-USED-WEIGHT-*`; `exchangeInfo.rateLimits` configures a local request-weight guard with a configurable headroom margin. 429/418 use `Retry-After` when present; transient 5xx and transport errors use bounded exponential retry. Other 4xx responses are not retried.

The public REST market-data-only host does not require authentication. No API credential is accepted by this adapter.

## Archive contract

Official paths mirror the Binance Public Data repository:

```text
/data/spot/daily/klines/{SYMBOL}/1d/{SYMBOL}-1d-YYYY-MM-DD.zip
/data/spot/monthly/klines/{SYMBOL}/1d/{SYMBOL}-1d-YYYY-MM.zip
```

A sibling `.CHECKSUM` file is requested for every archive. The SHA-256 is verified over the exact ZIP bytes before any file is stored. A missing checksum is recorded as `UNVERIFIED`; a mismatch prevents storage. Archive HTTP 404s are returned as missing URLs, not fabricated observations.

Downloads are byte-bounded and written through a temporary file followed by atomic replacement. Existing content is never overwritten. If Binance republishes a different archive under the same URL, the new bytes are stored beneath a digest-specific `revisions/{sha256}/` directory. The manifest records URL, symbol, interval, period/date, local path, retrieval timestamp, size, exact archive digest, expected checksum, checksum status, source-doc commit and ingestion profile.

### Timestamp profile boundary

Binance's Spot archive README states that timestamps from 2025-01-01 onward are microseconds. The archive locator therefore chooses:

- `binance_spot_kline_ms` for archive dates before 2025-01-01.
- `binance_spot_kline_us` for archive dates on or after 2025-01-01.

The selected profile is recorded in the download manifest. It must be passed explicitly to `HistoricalFileReader`; the parser must not infer timestamp units from numeric magnitude.

## Current instrument metadata

`ExchangeInfoClient` requests one explicit symbol and returns a timestamped current snapshot containing status, base/quote assets, permissions, canonicalized filters, exact raw response bytes, digest, and source-doc commit. This is a current observation only. It is not backdated or treated as historical listing/trading eligibility. Stage 3.5 owns the versioned metadata registry.

## Source-data terms and permitted use

The Vision archive terms (v1.1, 2026-12-21) and API Market Data Terms (v1.0, 2026-12-04) are separate. Both specify CC BY-NC-SA 4.0 plus supplemental terms. They permit non-commercial research and purely personal non-production historical backtesting. The Vision archive terms include a limited own-funds personal-trading permission; the API Market Data Terms do not provide the same exception. Neither route authorizes commercial customer-facing trading software or redistribution/hosting of raw datasets.

The repository remains non-production research software. This adapter has no trading operation. Any future commercial/customer-facing use or third-party operation is blocked pending a written Binance enterprise data licence and legal review. Do not commit downloaded archives or raw API datasets to Git.

## Explicit limitations

- Only Spot `1d` is implemented in this chunk, despite Binance supporting additional intervals.
- No automatic retry of missing archive dates; a 404 is reported so the caller can decide whether to revisit after publication.
- Archive download and ingestion are separate operations. The caller passes the manifest's `ingestion_profile_name` to Stage 3.1.
- `exchangeInfo` is current-only. Historical instrument eligibility is not inferred.
- Raw REST response bodies are returned in memory; durable persistence belongs to Stage 3.4 raw-source storage.
- Live WebSocket streams, all-symbol discovery and all-market archive downloads are out of scope.

## Validation

CI is the merge gate: Python 3.11, 3.12 and 3.13; all unit tests; Ruff lint/format; strict mypy. Network tests use deterministic fake transports and do not contact Binance.
