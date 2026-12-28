# Stage 4.2 — Deterministic Scheduler

## Scope

The scheduler is a serial historical-processing coordinator built on the Stage 4.2 version-3 event envelope, which adds an explicit derived-event ordinal. It provides canonical ordering, a bounded priority queue, logical simulation time, processing barriers, source/dataset completeness, deterministic timers and structured anomaly detection. It does not read wall-clock time or introduce asynchronous state mutation.

## Canonical event ordering

The primary key is (barrier_ts_ns, source_priority, source_sequence), ascending. Supplied source sequences sort before absent sequences; absence remains explicit and is never replaced by a row ordinal or internal sequence. Stable tie-breakers are source ID, source-record ordinal, internal ingestion sequence and derived-event ordinal. The internal ingestion sequence is required for queue admission. Distinct events with identical complete keys are rejected; event-ID reuse with changed semantic content is an integrity conflict.

## Queue and simulation clock

The heap-backed queue validates events against the explicit Stage 4.1 registry. Insert and pop are O(log n), peek is O(1), and snapshot inspection is O(n log n). Capacity is bounded when configured. Queue and scheduler snapshots are typed and versioned in memory and include the committed idempotency ledger needed to prevent duplicate state application after scheduler restore; Stage 4.3 owns durable serialization and integrity.

The simulation clock advances only from event barrier timestamps and records the last event and processed count. It is monotonic and independent of physical wall time.

## Barriers and completeness

A barrier processes every queued event at or before its boundary. Completion is blocked while eligible events remain and until the configured source watermarks or explicit materialized-dataset completeness boundary prove completeness through that timestamp. An open barrier can be resumed after completeness evidence advances. A terminal barrier cannot be reopened.

Late events earlier than committed simulation time, or at/before a source/dataset completeness watermark, are rejected with a structured error. Already-pending and already-committed duplicate deliveries remain idempotent. Historical correction requires restoring a checkpoint before the event and explicitly replaying/rebuilding.

## Watermarks and source anomalies

Watermarks are explicit source progress, monotonic per registered source, with configured allowed lateness. A materialized historical dataset can instead declare a final completeness boundary. No watermark is inferred from wall-clock time.

Sequence monitoring uses only supplied authoritative source sequence values. It detects gaps, repeats and event-time/source-sequence crossings. Missing sequence values remain absent. Receive-versus-exchange skew is only evaluated when a nonnegative tolerance is explicitly configured; no PTP or hardware-clock accuracy is claimed.

## Timers

Timers are represented by canonical TIMER_FIRED event envelopes in the same event queue. Timer IDs cannot be reused in one scheduler history. One-shot and bounded recurring timers support cancellation, deterministic recurrence indices and typed snapshots. Recurrence planning is preflighted with the event queue and committed only after the firing event's coordinator transaction succeeds.

## Derived events and transaction boundaries

Handlers remain synchronous and return transition proposals and derived events. The scheduler assigns deterministic internal ingestion sequences and derived-event ordinals, enforces per-dispatch and cascade-depth limits, and preflights queue capacity and ordering conflicts before invoking the coordinator's commit callback. The idempotency ledger is acknowledged only after the callback succeeds. Failed processing aborts the reservation and requeues the event for explicit retry.

## Public interfaces

- EventOrderingKey
- EventQueue, EventQueueSnapshot, QueueInsertStatus
- SimulationClock, SimulationClockSnapshot
- BarrierCoordinator, SimulationBarrier, BarrierStatus
- WatermarkTracker, WatermarkSnapshot
- SequenceMonitor, ClockSkewMonitor, SchedulerAnomaly
- TimerManager, TimerSnapshot, TimerState
- EventScheduler, SchedulerSnapshot, SchedulerStep

## Boundaries

The queue and scheduler snapshots are not yet a durable journal/checkpoint format. Event journaling, replay recovery and atomic durable checkpoint persistence belong to Stage 4.3. Stateful numerical operators and independent parity references belong to Stage 4.4 and 4.5.
