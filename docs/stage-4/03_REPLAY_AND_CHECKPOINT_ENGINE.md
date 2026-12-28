# Stage 4.3 — Event Journal, Replay and Checkpoint Engine

## Scope and public interfaces

Stage 4.3 adds durable, local event history and restartable scheduler snapshots on top of the Stage 4.1 event registry and Stage 4.2 scheduler.

Public interfaces are exported from `momentum_research_lab.engine.replay`:

- `EventJournal`, `JournalRecord`, `JournalStatus`, `JournalVerification`
- `ReplayEngine`, `ReplayMode`, `ReplayManifest`, `ReplayReport`
- `StateSnapshot`
- `CheckpointManifest`, `CheckpointBundle`, `CheckpointStore`
- `ReplayCompatibility`, `validate_checkpoint_compatibility`
- `RecoveryManager`, `RecoveryPlan`

The durable formats are explicitly versioned. The current journal record schema and checkpoint manifest/state snapshot schema are version 1. The scheduler snapshot is decoded into its explicit typed Stage 4.2 dataclasses; no dynamic class imports or unrestricted pickle loading are used.

## Event journal

The initial local journal is append-only UTF-8 JSON Lines. Each line is one immutable record and carries:

- Monotonic journal sequence.
- Typed event envelope and registered typed payload.
- Canonical scheduler ordering key, when scheduled.
- Lifecycle status and optional processing sequence.
- Source provenance and transition metadata.
- Semantic event-content digest.
- Previous-record SHA-256 and this record's SHA-256.
- Optional replay identifier.

The lifecycle distinguishes RECEIVED, VALIDATED, ACCEPTED, DISPATCHED, COMMITTED, REJECTED and FAILED. Event receipt is not equivalent to a committed state transition. A lifecycle transition table is enforced; event-ID reuse with changed semantic content is rejected.

On first use and whenever the on-disk file signature changes, the journal verifies the existing chain. Sequential appends use the cached verified tail while holding the local single-writer lock, append the complete newline-terminated record and fsync the file before returning. A new process re-verifies the chain before its first append; replay and recovery always perform a full verification. Verification checks contiguous journal sequence, previous-record linkage, event digest, ordering key and record checksum. A missing line, malformed record, duplicate sequence, truncated tail or checksum mismatch is a hard integrity error; damaged records are never silently skipped.

A trailing partial record may be removed only by the explicit `repair_trailing_partial_record()` operation. It truncates bytes after the last complete newline, fsyncs the file and re-verifies the remaining chain. It does not repair or skip a complete but corrupt record.

The current implementation deliberately uses one local journal file and one writer. A stale lock file left by process termination is not auto-expired; an operator must verify the prior writer is stopped before removing it. Journal rotation, archival segment compaction, retention/deletion policy and distributed writers are not implemented. These are operational extensions, not reasons to weaken append integrity.

## Replay

`ReplayEngine.accept()` records a typed input as RECEIVED, VALIDATED and ACCEPTED before processing. The scheduler is the sole event-ordering authority. Accepted root inputs are replayed in canonical scheduler order; deterministic handlers regenerate derived events, and recorded timer-schedule metadata recreates timer state and recurring firings.

The engine supports:

- FULL — start from the initial state and replay the selected accepted stream.
- CHECKPOINT — resume from a verified checkpoint and later accepted inputs.
- VERIFICATION — compare the reconstructed scheduler-state digest with an expected digest.
- PARTIAL_DIAGNOSTIC — explicitly bounded processing; the report is marked incomplete while events remain.

Partial diagnostic state must never be represented as a complete experiment. The caller supplies the state-commit callback and any application/operator state transitions. The replay manifest records dataset revision IDs, journal identity, ordering policy, configuration SHA-256, software version, code revision, numerical-library versions, optional random seed, scheduler version, operator version registry and checkpoint origin.

### Commit and crash semantics

The journal and an arbitrary caller-owned application state store do not share a distributed atomic transaction. Therefore the replay coordinator records DISPATCHED before invoking the caller's commit callback and records COMMITTED only after the scheduler transaction returns successfully. If a process dies after the caller commits but before COMMITTED is durable, recovery may invoke the callback again.

Accordingly, the callback must make its state transition atomic and idempotent by event identity, or commit application state and its own applied-event marker in the same local transaction. The engine does not claim impossible cross-store exactly-once semantics. Scheduler idempotency state is committed only after the callback succeeds; pending dispatch reservations are not restored as committed.

## Typed state snapshots

`StateSnapshot` contains:

- A versioned `SchedulerSnapshot` (pending queue, processed ordering keys, clock, timer states, barriers, watermarks, sequence monitor, idempotency ledger, cascade depths and anomalies).
- Application state as canonical JSON-compatible primitives.
- Operator state as canonical JSON-compatible primitives.

The decoder reconstructs only known Stage 4.2 dataclasses, domain identifiers, timestamps, enums and payloads. Unknown versions, missing fields, invalid identifiers, malformed values or unsupported payload types fail before mutable state is restored. Arbitrary Python object graphs are not serialized.

Stateful operator snapshots will be populated by Stage 4.4 through the explicit operator-state mapping; the current Stage 4.3 snapshot codec does not invent operator implementations.

## Checkpoint manifest and atomic publication

A checkpoint manifest records:

- Checkpoint, run and optional experiment identity.
- Simulation timestamp and last committed journal sequence/event.
- Snapshot relative path, byte size and SHA-256.
- Configuration hash and immutable dataset revision references.
- Code revision and component schema versions.
- Explicit creation metadata.

Checkpoint creation is permitted only at a scheduler transaction boundary. For non-initial checkpoints, the caller must provide a verified journal and the referenced journal sequence must identify the matching COMMITTED event.

Publication uses the existing Stage 3 `AtomicFileWriter`:

1. Serialize the fully typed state snapshot to canonical JSON bytes.
2. Calculate the snapshot SHA-256 and derive a provenance-bound checkpoint ID.
3. Atomically write and fsync the immutable snapshot.
4. Atomically write and fsync the manifest.
5. Atomically write the COMMITTED marker containing the manifest SHA-256.

A checkpoint without a valid commit marker is not discoverable as committed. Existing immutable files with different content are conflicts, not overwrites.

## Compatibility and recovery

Recovery first verifies the complete journal chain. It then discovers committed checkpoint candidates, verifies each marker, manifest and snapshot, validates typed state, and checks compatibility of:

- Exact configuration hash.
- Exact ordered dataset revision references.
- Supported component schema versions.
- Exact code revision when the caller enables that policy.

A candidate must reference a verified COMMITTED journal record (or the explicit initial boundary zero). The newest valid compatible boundary is selected. Corrupt, missing, unsupported or incompatible checkpoints are rejected and an earlier valid candidate may be used. If none is available, the caller may explicitly permit full replay; otherwise recovery fails closed.

The restored queue already contains all pending events captured by the checkpoint. Recovery schedules accepted inputs whose first acceptance or later lifecycle transition occurred after the checkpoint boundary, and also retains any still-pending ACCEPTED, DISPATCHED or FAILED input even when it was first accepted before the boundary. This closes the gap where an event was durably accepted but not yet present in the checkpoint queue. If the restored idempotency ledger already proves that such an event committed, scheduler admission deduplicates it without reapplying state. The checkpoint also restores committed idempotency state, pending timers, watermarks and processed ordering-key history.

## Failure semantics

- Corrupt journal record or hash-chain break: fail closed; no implicit skip.
- Truncated trailing append: fail closed until explicit tail repair.
- Invalid/unsupported event schema: record rejection when the envelope/payload is representable by the typed registry; never dispatch it.
- Checkpoint without COMMITTED marker: ignore as uncommitted.
- Checksum mismatch, unknown schema, wrong configuration, wrong dataset revision or unsupported component version: reject checkpoint.
- No compatible checkpoint: explicit full replay or fail; never silently restore incompatible state.
- Caller commit failure: journal FAILED, abort idempotency reservation, leave event retryable.
- Crash after caller commit but before journal COMMITTED: callback may be retried; idempotent application commit is required.

## Deliberate boundaries and remaining work

- The journal is a single local JSONL file; no segment rotation, archive compaction or retention automation.
- The journal does not provide a distributed multi-writer protocol.
- Application and operator snapshot payloads are restricted to canonical JSON-compatible state. Stage 4.4 supplies concrete operator snapshots.
- Configuration changes are represented by the existing event schema; validated configuration-transition application and migration policy remain to be integrated.
- Stage 4.5 must add independent end-to-end full-replay/checkpoint-replay parity demonstrations using a validated Stage 3 fixture dataset, plus adversarial future-event perturbation.
- No strategy, portfolio, OMS, live market connectivity or live trading behavior is added.
