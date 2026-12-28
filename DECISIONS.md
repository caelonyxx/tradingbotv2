# Momentum Research Lab — Decision Log

This repository decision log records implementation decisions and owner-confirmed clarifications. The original Stage 1 ADR source documents remain in the user's project Library and should be mirrored into docs/stage-1 before Stage 3's final documentation freeze.

## D-001 — Python and package layout

Use Python 3.11–3.13 and a src-layout package. Keep one authoritative package version. Validate the supported interpreter matrix in CI.

## D-002 — Dependency management

Use uv 0.10.0 for dependency resolution and commit uv.lock. CI uses uv sync --locked. Compatibility ranges remain in pyproject.toml; the lock captures the resolved project runtime and development graph. Build-system requirements remain separately bounded in pyproject.toml.

## D-003 — Financial and timestamp representations

Use Decimal for financial values and integer UTC epoch nanoseconds through TimestampNs for authoritative time. Python datetime conversion is limited to microsecond precision and must not replace the integer representation.

## D-004 — Configuration boundary

Use immutable Pydantic v2 configuration models and safe YAML loading with duplicate-key rejection. Configuration is independent of domain and infrastructure. Environment overrides are explicit and allowlisted.

## D-005 — Canonical serialization and hashing

Use the Stage 2 domain serializer as the canonical representation. Infrastructure serialization delegates to it. Use SHA-256 for persistent content and canonical-value digests; never use Python's built-in hash for persistent identity.

## D-006 — Infrastructure side effects

Filesystem creation, atomic writes, logging configuration, metadata collection and run-context creation are explicit operations. Importing a package or module must not perform them.

## ADR-015 — Point-in-time record availability naming (owner-confirmed)

The record field is as_of_ingest_ns. The immutable ingestion query cutoff is snapshot_cutoff_ns. These names are not interchangeable.

For a point-in-time query, filter candidate records before revision selection using both:
1. knowledge_ts_ns <= decision_ts_ns.
2. as_of_ingest_ns <= snapshot_cutoff_ns.

Only after these filters may the query select the applicable source revision using the established deterministic revision/tie-break contract. Physical ingestion time, if captured, is separate provenance and is not substituted for logical availability.

**Owner confirmation:** The corrected naming and filter-before-revision-selection rule were explicitly approved on 2026-12-28.

## D-007 — Stage 3 source boundary

Stage 3 initial retrieval is public, read-only Binance Spot historical data. No private endpoints, credentials, live feeds, futures, options, margin, perpetual contracts or trading operations.

## D-008 — Stage 4 state-transition authority

Stage 4 uses one authoritative synchronous coordinator for state mutation. Event order and barrier semantics are deterministic. No uncontrolled asynchronous consumers or parallel state mutation.

## D-009 — Scope separation

Stage 3 owns ingestion, data quality, source adapters, immutable dataset storage and time-versioned instrument metadata. Stage 4 owns typed events, deterministic scheduling, replay/checkpoints, stateful computation and numerical parity. Strategy, portfolio optimization, OMS and live execution remain excluded unless separately authorized.


## D-010 — Binance Spot public historical source contract (verified 2026-12-28)

Official source documentation was inspected before Stage 3 implementation. The following upstream refs were current on the retrieval date:

- binance/binance-spot-api-docs/rest-api.md — commit d5b6f12700648889535c0908d1239244ea5b7a9a.
- binance/binance-spot-api-docs/faqs/market_data_only.md — commit b76644e5e34dc800d148f133620ed5798333163d.
- binance/binance-public-data/README.md — commit e01e34a0b0cd91d62386a5a237190a3167138bae.
- binance/binance-public-data/python/download-kline.py — commit 1be67917f7e8b27d60f2ce3d58493cd927601a90.
- binance/binance-public-data/python/utility.py — commit 588e459db1258a12d8dcc3aaa4921014bea752c9.

Verified contracts:

1. The Spot REST kline endpoint is GET /api/v3/klines. It requires symbol and interval; startTime/endTime are optional; timeZone defaults to UTC; documented limit defaults to 500 and maximum is 1000; endpoint weight is 2; source is Database.
2. REST timestamp fields default to milliseconds. X-MBX-TIME-UNIT:MICROSECOND requests microsecond response timestamps; time parameters accept milliseconds or microseconds.
3. Public market-data REST calls use https://data-api.binance.vision. The Market Data Only FAQ states that these endpoints do not require authentication or an API key.
4. The kline response contains open time, OHLC, base volume, close time, quote volume, trade count, taker-buy base volume, taker-buy quote volume and Ignore. Preserve all useful fields; Ignore may be excluded only after validating the declared schema.
5. Binance Public Data Spot archive timestamps from 2025-01-01 onward are microseconds. The archive README describes daily and monthly files; daily data becomes available the next day and monthly data at the first Monday of the month.
6. The official downloader confirms archive paths under data/spot/{daily|monthly}/klines/{SYMBOL}/{interval}/. Monthly filenames use SYMBOL-interval-YYYY-MM.zip; daily filenames use SYMBOL-interval-YYYY-MM-DD.zip.
7. Each archive ZIP has a sibling .CHECKSUM file. The documented verification uses sha256sum -c / shasum -a 256 -c; calculate SHA-256 over the exact downloaded ZIP bytes before extraction.
8. The Public Data README explicitly notes that archived files may be updated later when issues are discovered. Preserve downloaded archive revisions and their checksums; never overwrite a previously verified revision.
9. REST rate governance must monitor X-MBX-USED-WEIGHT headers. HTTP 429 requires backoff; repeated violations can produce HTTP 418 IP bans. Retry-After is expressed in seconds. Do not retry all HTTP errors indiscriminately.

Implementation consequences: use explicit source timestamp units (REST request header and archive-era profile), do not use magnitude guessing, preserve exact ZIP bytes, treat missing checksums as UNVERIFIED, and do not infer historical instrument listing/eligibility from current exchangeInfo snapshots.
