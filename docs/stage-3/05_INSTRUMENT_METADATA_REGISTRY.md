# Stage 3.5 — Time-Versioned Instrument Metadata Registry

## Identity

The registry consumes an explicit canonical `InstrumentId` mapping. Display symbols are venue-specific identifiers, not permanent internal identity. The mapping retains venue, venue symbol, canonical symbol, base currency and quote currency. Duplicate or overlapping venue-symbol mappings to different canonical instruments are rejected; no silent remapping is permitted. A venue-symbol change for the same canonical instrument closes the prior mapping at the first observed change and creates a new immutable mapping revision. Reusing a symbol for a different instrument requires an explicit evidence-backed closure through `close_identity_mapping`; the closure carries its evidence reference and is never backdated without that evidence.

## Public metadata source

`ExchangeInfoClient` retrieves the public Binance Spot `/api/v3/exchangeInfo` response for one explicitly requested symbol. The exact raw response is persisted through `RawStore`, and the metadata snapshot stores its SHA-256, retrieval time, source documentation commit, raw response path, permissions and source filters.

A current exchange-information response is only a current snapshot. Its validity begins at the observed retrieval timestamp; it is never backdated to historical years. The registry does not invent listing dates, delisting dates, historical status, or historical trading constraints. Explicit evidence-backed closures can record a valid-to boundary and delisting date; unsupported dates remain `None`.

## Filter normalization

The mapper recognizes the documented Binance Spot filter families:

- `PRICE_FILTER`: minimum price, maximum price and tick size. A zero field is treated as disabled.
- `LOT_SIZE`: minimum/maximum quantity and quantity step.
- `MARKET_LOT_SIZE`: market-order quantity limits and step.
- `MIN_NOTIONAL` and `NOTIONAL`: minimum and maximum notional values where supplied.

All source filters are retained verbatim. Unrecognized filter types are separately recorded for compatibility review. Missing historical constraints remain `None`; no placeholder tick or lot size is invented.

## Immutable snapshots and revisions

A raw response object is content-addressed by its SHA-256. A metadata snapshot revision additionally identifies the retrieval observation and schema context, so identical response bytes retrieved at a later time may create a distinct metadata revision with a later knowledge/availability timestamp. Exact re-ingestion of the same observation is idempotent; attempting to replace an existing revision ID with different content fails. Prior snapshots remain available.

`InstrumentMetadataRecord` records valid time, logical availability, physical retrieval time, revision sequence, response hash, schema version, normalized constraints, original filters, unknown filters and raw response path.

## Point-in-time lookup

Lookup requires:

- Canonical instrument.
- Market valid-time timestamp.
- Simulated decision timestamp.
- Immutable snapshot cutoff.

A record is eligible only when its valid-time interval contains the requested market timestamp, its knowledge time is not later than the decision, and its as-of-ingest timestamp is not later than the snapshot cutoff. The greatest eligible `(knowledge_ts_ns, revision_seq)` wins. No eligible record returns an explicit status; the registry never substitutes the newest current snapshot.

## Public interfaces

- `create_identity`: explicit canonical identity mapping.
- `map_binance_filters`: validated normalized constraints with raw filter preservation.
- `InstrumentRegistry`: immutable snapshot persistence, identity resolution, revision listing and strict as-of lookup.
- `lookup_metadata_as_of`: result status distinguishes no valid record, unknown availability, not-yet-known and outside-snapshot cases.
- `load_binance_instrument`: public exchangeInfo loading path.

## Limitations

Historical listing/delisting dates and historical precision/quantity constraints are not fabricated. When no historical evidence exists, the registry returns no eligible historical metadata or returns a record with explicitly unknown constraints. The current exchangeInfo snapshot remains separately queryable from historical claims.

## Validation

The Stage 3.5 test suite covers canonical identity mapping, filter parsing, unknown filter retention, snapshot serialization, raw-response provenance, immutable revision persistence, symbol collisions, current-versus-historical separation, unknown constraints and strict as-of cutoffs. CI remains the release acceptance gate.
