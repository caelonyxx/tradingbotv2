"""Bounded, snapshotable idempotency ledger for restart-safe event dispatch."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import EventId
from momentum_research_lab.engine.events.results import DuplicateReason


@dataclass(frozen=True, slots=True)
class IdempotencySnapshot:
    schema_version: int
    entries: tuple[tuple[str, str | None], ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported idempotency snapshot schema version")
        event_ids = [item[0] for item in self.entries]
        keys = [item[1] for item in self.entries if item[1] is not None]
        if len(event_ids) != len(set(event_ids)) or len(keys) != len(set(keys)):
            raise ValueError("idempotency snapshot contains duplicate identities")


class IdempotencyLedger:
    def __init__(
        self,
        *,
        max_entries: int | None = None,
        snapshot: IdempotencySnapshot | None = None,
    ) -> None:
        if max_entries is not None and (
            isinstance(max_entries, bool) or max_entries < 1
        ):
            raise ValueError("max_entries must be positive when supplied")
        self.max_entries = max_entries
        self._entries: OrderedDict[str, str | None] = OrderedDict()
        if snapshot is not None:
            if max_entries is not None and len(snapshot.entries) > max_entries:
                raise ValueError("snapshot exceeds configured idempotency retention")
            self._entries.update(snapshot.entries)

    def duplicate_reason(
        self, event_id: EventId, idempotency_key: str | None
    ) -> DuplicateReason | None:
        event_key = str(event_id)
        if event_key in self._entries:
            return DuplicateReason.EVENT_ID
        if idempotency_key is not None and idempotency_key in self._entries.values():
            return DuplicateReason.IDEMPOTENCY_KEY
        return None

    def mark_applied(self, event_id: EventId, idempotency_key: str | None) -> None:
        duplicate = self.duplicate_reason(event_id, idempotency_key)
        if duplicate is not None:
            raise ValueError(f"cannot mark duplicate event as applied: {duplicate.value}")
        self._entries[str(event_id)] = idempotency_key
        if self.max_entries is not None:
            while len(self._entries) > self.max_entries:
                self._entries.popitem(last=False)

    def snapshot(self) -> IdempotencySnapshot:
        return IdempotencySnapshot(1, tuple(self._entries.items()))

    @classmethod
    def restore(
        cls, snapshot: IdempotencySnapshot, *, max_entries: int | None = None
    ) -> IdempotencyLedger:
        return cls(max_entries=max_entries, snapshot=snapshot)

    def __len__(self) -> int:
        return len(self._entries)
