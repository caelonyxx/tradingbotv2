# Stage 2.3 — Domain Model and Schema Specification

**Status:** Implemented; validation pending.  
**Schema version:** 1  
**Ownership:** momentum_research_lab.domain

## Design boundaries

The domain package owns canonical identities, exact financial primitives, stable enumerations, immutable records, and their serialization contract. It does not load YAML, parse CSV, access exchange APIs, persist Parquet, dispatch events, calculate strategy features, value portfolios, or submit orders.

Records use frozen, slotted dataclasses. External identifiers are validated string subclasses with distinct runtime types. Financial quantities use Decimal; UTC event times use integer epoch nanoseconds. No implicit FX conversion or Decimal-to-float conversion is provided.

## Entity catalog

| Module | Public records / types | Responsibility |
|---|---|---|
| identifiers.py | InstrumentId, VenueId, StrategyId, ExperimentId, DatasetId, DatasetRevisionId, RunId, EventId, OrderId, FillId, SourceId | Stable identifiers; canonical instrument identity is distinct from display ticker |
| enums.py | InstrumentStatus, MarketDataInterval, SignalDirection, OrderSide, OrderType, OrderStatus, ExecutionModel, EventType, LiquidityFlag, Environment, AllocationPolicy, DatasetStatus | Stable serialized values |
| primitives.py | TimestampNs, Currency, Price, Quantity, Money, PortfolioWeight, BasisPoints, PriceTicks, QuantityLots | Exact numerical values and UTC timestamp conversion |
| instruments.py | InstrumentIdentity, InstrumentConstraints, InstrumentMetadataRecord | Identity and valid-time versioned constraints/status |
| market_data.py | DailyBar | Completed canonical daily OHLCV observation and availability timestamp |
| signals.py | StrategySignal, TargetWeight, TargetPortfolio | Typed strategy outputs and proposed target weights; no portfolio mutation |
| portfolio.py | CashBalance, Position, PortfolioSnapshot | Structural portfolio state only; no valuation or booking algorithms |
| orders.py | OrderIntent, ExecutionReport, Fill | Canonical simulated-order and fill records; no OMS behavior |
| experiments.py | ExperimentManifest | Immutable experiment/run provenance and reproducibility metadata |
| events.py | EventEnvelope | Event schema only; no queue or dispatcher |
| serialization.py | to_primitive, canonical_json_bytes, canonical_json_text, versioned_domain_record | Deterministic JSON-compatible representation and schema version envelope |

## Identifier and numerical conventions

Identifiers are trimmed, nonempty ASCII strings up to 128 characters matching an explicit safe character set. They preserve case and compare as their string values; separate identifier classes prevent accidental type interchange in typed APIs. Canonical instrument IDs are not venue symbols.

Currency codes are uppercased and restricted to 3–12 ASCII letters. Price must be positive; Quantity and basis points must be nonnegative; portfolio weight is bounded to [-1, 1]. Decimal NaN and infinities are rejected. Floats and booleans are rejected at exact Decimal primitive boundaries. Money arithmetic is permitted only for equal currencies.

TimestampNs is a nonnegative integer epoch-nanosecond value. Naive datetimes are rejected. Python datetime conversions have microsecond input/output precision; the original integer TimestampNs remains the lossless representation and datetime conversion truncates sub-microsecond remainder.

## Time and availability semantics

DailyBar uses a half-open bar interval [bar_start_ns, bar_end_ns). A completed bar cannot be available before bar_end_ns. available_at_ns is distinct from bar end and is the timestamp a later point-in-time layer must use for knowledge eligibility. The model does not perform PIT filtering or revision selection. Metadata records retain valid-time and ingest-time fields separately; as_of_ingest_ns is not collapsed into valid time.

## Financial and portfolio semantics

CashBalance amounts are nonnegative and denominated in the declared currency. Position monetary fields share one currency; a nonzero position must include an average entry price. PortfolioSnapshot NAV must use reporting currency and duplicate cash currencies / instrument positions are rejected. Exposure values are finite, and gross exposure is nonnegative. These are structural checks only: no valuation algorithm or financial reconciliation is claimed.

Target weights are distinct from actual position quantities. TargetPortfolio requires unique instruments and aligned decision timestamps. It does not enforce a particular allocation algorithm or mutate portfolio state.

OrderIntent requires positive requested quantity; LIMIT orders require a limit price and MARKET orders forbid one. ExecutionReport enforces filled quantity no greater than accepted quantity, and filled plus leaves equal accepted quantity. Fill requires positive quantity and nonnegative finite fee. Time-valid instrument precision checks are deferred to later execution/data stages.

## Event and experiment provenance

ExperimentManifest pins dataset revision, universe, execution model, config hash, code revision, creation timestamp, and optional seed. EventEnvelope keeps exchange, receive, and ingestion timestamps separate; absent exchange/receive times remain None. Historical bars must not fabricate unavailable receive timestamps. Neither type performs execution or event dispatch.

## Serialization contract

Schema version 1 is used by versioned_domain_record. Decimal values serialize as normalized decimal strings; TimestampNs as JSON integers; enums as stable string values; aware datetimes as UTC ISO-8601 strings; tuples as arrays; mapping keys are sorted. NaN and infinity are rejected. Canonical JSON uses UTF-8, sorted keys, and compact separators. Unknown schema versions are not silently migrated; typed reconstruction is intentionally not provided until a versioned decoder is defined.

## Validation coverage

Unit tests cover identifiers, primitive constraints, currency arithmetic, datetime conversion, instrument validity ranges, OHLC and availability rules, target uniqueness, immutable records, portfolio structure, order/fill quantity relationships, experiment hashes, event timestamp ordering, and canonical serialization. Hypothesis tests exercise timestamp, basis-point, and portfolio-weight domains.

## Explicit limitations

This chunk does not provide a full Arrow/Parquet schema registry, a general typed decoder, full ISO-4217 currency registry, fractional-nanosecond datetime object, or accounting reconciliation. The initial interval enum intentionally contains only the specified daily interval. Schema migration is explicit and not implemented without a prior schema version.
