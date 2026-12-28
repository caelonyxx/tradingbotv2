"""Bounded, snapshotable idempotency ledger for restart-safe event dispatch."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.engine.errors import IdempotencyConflictError
from momentum_research_lab.engine.events.results import DuplicateReason


@dataclass(frozen=True, slots=True)
class IdempotencySnapshot:
    schema_version: int
    entries: tuple[tuple[str, str | None, str], ...]

    def __post_init__(self) -> None:
        if (
            isinstance(self.schema_version, bool)
            or not isinstance(self.schema_version, int)
            or self.schema_version != 1
        ):
            raise ValueError("unsupported idempotency snapshot schema version")
        event_ids = [item[0] for item in self.entries]
        keys = [item[1] for item in self.entries if item[1] is not None]
        if any(not event_id.strip() for event_id, _, _ in self.entries):
            raise ValueError("idempotency snapshot event IDs must be nonempty")
        if any(key is not None and not key.strip() for _, key, _ in self.entries):
            raise ValueError("idempotency snapshot keys must be nonempty when supplied")
        if any(
            len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest)
            for _, _, digest in self.entries
        ):
            raise ValueError("idempotency snapshot digests must be lowercase SHA-256")
        if len(event_ids) != len(set(event_ids)) or len(keys) != len(set(keys)):
            raise ValueError("idempotency snapshot contains duplicate identities")


class IdempotencyLedger:
    """Separate prepared deliveries from committed event applications.

    Only committed entries are serialized. An interrupted pending dispatch is
    intentionally replayable; it must not be mistaken for a committed state
    transition after process restart. Event identity conflicts are detected by
    comparing the canonical envelope digest, not silently treated as duplicates.
    """

    def __init__(
        self,
        *,
        max_entries: int | None = None,
        snapshot: IdempotencySnapshot | None = None,
    ) -> None:
        if max_entries is not None and (
            isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1
        ):
            raise ValueError("max_entries must be a positive integer when supplied")
        self.max_entries = max_entries
        self._entries: OrderedDict[str, tuple[str | None, str]] = OrderedDict()
        self._pending: dict[str, tuple[str | None, str]] = {}
        if snapshot is not None:
            if max_entries is not None and len(snapshot.entries) > max_entries:
                raise ValueError("snapshot exceeds configured idempotency retention")
            self._entries.update(
                (event_id, (idempotency_key, digest))
                for event_id, idempotency_key, digest in snapshot.entries
            )

    def duplicate_reason(
        self, event_id: EventId, idempotency_key: str | None, event_digest: str
    ) -> DuplicateReason | None:
        event_key = str(event_id)
        committed = self._entries.get(event_key)
        if committed is not None:
            if committed[1] != event_digest:
                raise IdempotencyConflictError(
                    "event ID was reused with different envelope content",
                    context={"event_id": event_key},
                )
            return DuplicateReason.EVENT_ID
        pending = self._pending.get(event_key)
        if pending is not None:
            if pending[1] != event_digest:
                raise IdempotencyConflictError(
                    "pending event ID was reused with different envelope content",
                    context={"event_id": event_key},
                )
            return DuplicateReason.EVENT_ID_IN_FLIGHT
        if idempotency_key is not None:
            for stored_key, stored_digest in self._entries.values():
                if stored_key == idempotency_key:
                    if stored_digest != event_digest:
                        raise IdempotencyConflictError(
                            "idempotency key was reused with different envelope content",
                            context={"idempotency_key": idempotency_key},
                        )
                    return DuplicateReason.IDEMPOTENCY_KEY
            for stored_key, stored_digest in self._pending.values():
                if stored_key == idempotency_key:
                    if stored_digest != event_digest:
                        raise IdempotencyConflictError(
                            "pending idempotency key was reused with different envelope content",
                            context={"idempotency_key": idempotency_key},
                        )
                    return DuplicateReason.IDEMPOTENCY_KEY_IN_FLIGHT
        return None

    def begin(
        self, event_id: EventId, idempotency_key: str | None, event_digest: str
    ) -> DuplicateReason | None:
        duplicate = self.duplicate_reason(event_id, idempotency_key, event_digest)
        if duplicate is not None:
            return duplicate
        self._pending[str(event_id)] = (idempotency_key, event_digest)
        return None

    def commit(self, event_id: EventId) -> None:
        event_key = str(event_id)
        if event_key not in self._pending:
            raise ValueError("event has no pending dispatch to commit")
        self._entries[event_key] = self._pending.pop(event_key)
        if self.max_entries is not None:
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def abort(self, event_id: EventId) -> None:
        self._pending.pop(str(event_id), None)

    def mark_applied(
        self, event_id: EventId, idempotency_key: str | None, event_digest: str
    ) -> None:
        """Compatibility helper for callers that have already committed state."""
        duplicate = self.begin(event_id, idempotency_key, event_digest)
        if duplicate is not None:
            raise ValueError(f"cannot mark duplicate event as applied: {duplicate.value}")
        self.commit(event_id)

    def snapshot(self) -> IdempotencySnapshot:
        return IdempotencySnapshot(
            1,
            tuple(
                (event_id, idempotency_key, digest)
                for event_id, (idempotency_key, digest) in self._entries.items()
            ),
        )

    @classmethod
    def restore(
        cls, snapshot: IdempotencySnapshot, *, max_entries: int | None = None
    ) -> IdempotencyLedger:
        return cls(max_entries=max_entries, snapshot=snapshot)

    def __len__(self) -> int:
        return len(self._entries)
