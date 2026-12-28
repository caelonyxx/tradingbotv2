"""Snapshotable O(1) idempotency ledger for deterministic event dispatch."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Self

from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.engine.errors import IdempotencyConflictError
from momentum_research_lab.engine.events.results import DuplicateReason


def _validate_digest(event_digest: str) -> None:
    if (
        not isinstance(event_digest, str)
        or len(event_digest) != 64
        or any(character not in "0123456789abcdef" for character in event_digest)
    ):
        raise ValueError("event digest must be lowercase SHA-256")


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
        event_ids: list[str] = []
        keys: list[str] = []
        for entry in self.entries:
            if not isinstance(entry, tuple) or len(entry) != 3:
                raise ValueError("idempotency snapshot entries must be three-item tuples")
            event_id, idempotency_key, event_digest = entry
            if not isinstance(event_id, str) or not event_id.strip():
                raise ValueError("idempotency snapshot event IDs must be nonempty strings")
            if idempotency_key is not None:
                if not isinstance(idempotency_key, str) or not idempotency_key.strip():
                    raise ValueError("idempotency snapshot keys must be nonempty strings")
                keys.append(idempotency_key)
            _validate_digest(event_digest)
            event_ids.append(event_id)
        if len(event_ids) != len(set(event_ids)) or len(keys) != len(set(keys)):
            raise ValueError("idempotency snapshot contains duplicate identities")


class IdempotencyLedger:
    """Separate prepared deliveries from committed event applications.

    Event and source-key lookups are O(1). Only committed entries are serialized;
    interrupted pending dispatches remain replayable after process restart.
    Retention is unlimited by default or explicitly bounded by FIFO entry count.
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
        self._committed_keys: dict[str, tuple[str, str]] = {}
        self._pending: dict[str, tuple[str | None, str]] = {}
        self._pending_keys: dict[str, tuple[str, str]] = {}
        if snapshot is not None:
            if max_entries is not None and len(snapshot.entries) > max_entries:
                raise ValueError("snapshot exceeds configured idempotency retention")
            for event_id, idempotency_key, event_digest in snapshot.entries:
                self._entries[event_id] = (idempotency_key, event_digest)
                if idempotency_key is not None:
                    self._committed_keys[idempotency_key] = (event_id, event_digest)

    @staticmethod
    def _validate_identity(
        event_id: EventId, idempotency_key: str | None, event_digest: str
    ) -> None:
        if not isinstance(event_id, EventId):
            raise TypeError("event_id must be an EventId")
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str) or not idempotency_key.strip()
        ):
            raise ValueError("idempotency_key must be nonempty when supplied")
        _validate_digest(event_digest)

    def duplicate_reason(
        self, event_id: EventId, idempotency_key: str | None, event_digest: str
    ) -> DuplicateReason | None:
        self._validate_identity(event_id, idempotency_key, event_digest)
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
            committed_key = self._committed_keys.get(idempotency_key)
            if committed_key is not None:
                if committed_key[1] != event_digest:
                    raise IdempotencyConflictError(
                        "idempotency key was reused with different envelope content",
                        context={"idempotency_key": idempotency_key},
                    )
                return DuplicateReason.IDEMPOTENCY_KEY
            pending_key = self._pending_keys.get(idempotency_key)
            if pending_key is not None:
                if pending_key[1] != event_digest:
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
        event_key = str(event_id)
        self._pending[event_key] = (idempotency_key, event_digest)
        if idempotency_key is not None:
            self._pending_keys[idempotency_key] = (event_key, event_digest)
        return None

    def commit(self, event_id: EventId) -> None:
        event_key = str(event_id)
        if event_key not in self._pending:
            raise ValueError("event has no pending dispatch to commit")
        idempotency_key, event_digest = self._pending.pop(event_key)
        if idempotency_key is not None:
            self._pending_keys.pop(idempotency_key, None)
            self._committed_keys[idempotency_key] = (event_key, event_digest)
        self._entries[event_key] = (idempotency_key, event_digest)
        if self.max_entries is not None:
            while len(self._entries) > self.max_entries:
                evicted_event_id, (evicted_key, _) = self._entries.popitem(last=False)
                if evicted_key is not None:
                    self._committed_keys.pop(evicted_key, None)

    def abort(self, event_id: EventId) -> None:
        event_key = str(event_id)
        pending = self._pending.pop(event_key, None)
        if pending is not None and pending[0] is not None:
            self._pending_keys.pop(pending[0], None)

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
    ) -> Self:
        return cls(max_entries=max_entries, snapshot=snapshot)

    def __len__(self) -> int:
        return len(self._entries)
