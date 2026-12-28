# Stage 4.1 — Event Schema and Synchronous Event Bus

## Scope and compatibility

Stage 4.1 evolves the existing Stage 2 `domain.events.EventEnvelope` and `domain.enums.EventType`. It does not introduce a second envelope, event identifier or timestamp primitive. Existing serialized enum values, including `BAR_AVAILABLE`, remain available. The expanded envelope is schema version 2; the Stage 4 registry accepts only registered version-2 event payload contracts and rejects unsupported versions.

The canonical envelope separates:

- `exchange_ts_ns`: source/market event timestamp, if known.
- `recv_ts_ns`: source receive timestamp, if known.
- `ingest_ts_ns`: internal ingestion timestamp.
- `available_at_ns`: logical timestamp at which historical information is allowed to become visible.
- `barrier_ts_ns`: scheduler ordering timestamp, never earlier than known logical availability.

It also distinguishes source sequence, source record ordinal and internal ingestion sequence. Missing source sequence and receive timestamps remain `None`; they are not fabricated.

## Event identity

Market-data event IDs are deterministic SHA-256 identities over source ID, canonical instrument ID, interval, source-record identity and source revision. Including the source revision ensures that corrected observations remain distinct events. Derived event IDs are based on parent event, handler identity, derived ordinal and event type.

Event ID, idempotency key, source record identity, content digest, correlation ID and causation ID are separate concepts. Root events default their idempotency key to an event-ID-derived key and their correlation root to their own event ID; derived events retain the parent's correlation root and set causation to the immediate parent.

## Typed payloads and registry

The explicit registry maps each supported EventType to a typed payload class, schema version and permitted producer category. The envelope declares its producer category and the registry enforces an exact match. The registry also declares required envelope and payload fields and a serializer identity; every dispatchable event requires a barrier timestamp, and market-data events additionally require logical availability. Registration order is explicit and deterministic. A conflicting definition, unsupported event type, mismatched payload type, unapproved producer category or unsupported schema version fails with a structured event-engine error.

Payload categories include immutable Stage 3 market-data references, timers, data-quality anomalies, downstream entity references and system events. Large market-data records are not copied into arbitrary payload dictionaries. Stage 4 taxonomy entries for trade/book or later strategy/portfolio/execution producers are schema reservations only; Stage 3 currently supplies daily OHLCV data and Stage 4 does not fabricate missing producers.

## Synchronous bus and handler contract

Handlers are explicitly registered with stable identity, subscribed event types and integer priority. Invocation order is ascending priority, then lexicographic handler ID. The event bus is synchronous and serial.

A handler returns a `HandlerResult` containing state-transition proposals and/or derived event envelopes. Handlers must not mutate shared state or perform external side effects. The authoritative coordinator owns state mutation and commits proposals only after every required handler succeeds.

Derived events must:
- Pass the same registry/schema validation.
- Use an event ID distinct from the parent.
- Set `causation_id` to the parent event ID.
- Inherit the parent's correlation ID, or use the parent event ID as the correlation root.
- Have unique derived IDs and transition IDs within one dispatch result.

An unhandled event is an explicit error. Handler exceptions and invalid derived events abort the prepared dispatch and release its idempotency reservation. No failed handler is silently skipped.

## Transaction-aware idempotency

The ledger distinguishes committed applications from pending dispatches.

1. `dispatch` validates the event and reserves its event ID/idempotency key.
2. A repeated pending delivery is returned as a duplicate with an in-flight reason.
3. Handlers execute in stable order and return proposals.
4. The caller commits all state proposals transactionally.
5. Only after that commit does the caller call `EventBus.commit(result)`.
6. If the state transaction fails, the caller calls `EventBus.abort(result)`; the event remains eligible for retry.

The ledger compares a canonical semantic event-content digest (excluding delivery/event IDs and the idempotency key itself) so exact redelivery is distinguished from reusing an event ID or key with changed content; changed content is an integrity conflict. Only committed ledger entries are included in the idempotency snapshot. Pending work is deliberately not serialized as committed; after interruption, the journal/replay layer must retry it. Retention is unlimited by default or explicitly bounded by FIFO entry count. A corrected source revision must use a distinct idempotency key.

The ledger snapshot is a typed schema-version-1 record. Stage 4.3 is responsible for persisting it atomically with corresponding state checkpoints.

## Public interfaces

- `EventEnvelope`: canonical immutable envelope in `domain.events`.
- `EventType`: additive stable taxonomy in `domain.enums`.
- `EventRegistry`, `EventDefinition`, `build_default_event_registry`.
- `EventBus`, `HandlerRegistration`.
- `HandlerResult`, `StateTransitionProposal`, `DispatchResult`.
- `IdempotencyLedger`, `IdempotencySnapshot`.
- `bar_close_event`: converts a validated Stage 3 `DailyBar` and pinned dataset revision into a typed `BAR_CLOSE` event using `as_of_ingest_ns` for availability.
- `market_data_event_id`, `derived_event_id`, `event_idempotency_key`, `event_content_digest`.

## Validation

The chunk tests cover envelope timestamp/sequence validation, deterministic and revision-aware event identity, complete registry mapping, schema and payload mismatch, conflicting definitions, handler order, duplicate handler registration, duplicate event/idempotency delivery, pending/committed distinctions, failure rollback, derived-event causality and restart-safe ledger snapshots.

No strategy computation, scheduler, persistent journal, checkpoint store, portfolio accounting, order execution or live connectivity is implemented in this chunk.
