"""Append-only financial journal with deterministic hash chaining and fsync persistence."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from momentum_research_lab.data.storage.atomic_writer import SingleWriterLock
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.transactions import LedgerTransaction, TransactionType


@dataclass(frozen=True, slots=True)
class LedgerJournalSnapshot:
    schema_version: int
    transactions: tuple[LedgerTransaction, ...]


class LedgerJournal:
    """Single-writer JSONL ledger journal; an incomplete tail is a hard failure."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._transactions: list[LedgerTransaction] = []
        self._by_idempotency: dict[str, str] = {}
        self.path = None if path is None else Path(path).expanduser().resolve()
        if self.path is not None and self.path.exists():
            self._load()

    @property
    def transactions(self) -> tuple[LedgerTransaction, ...]:
        return tuple(self._transactions)

    @property
    def last_hash(self) -> str:
        return self._transactions[-1].record_hash if self._transactions else "0" * 64

    def append(self, transaction: LedgerTransaction) -> None:
        self._validate_append(transaction)
        if self.path is not None:
            lock_path = self.path.with_suffix(self.path.suffix + ".lock")
            with SingleWriterLock(lock_path):
                if self.path.exists():
                    disk_transactions = LedgerJournal(self.path).transactions
                    disk_last = disk_transactions[-1].record_hash if disk_transactions else "0" * 64
                    disk_count_changed = len(disk_transactions) != len(self._transactions)
                    if disk_count_changed or disk_last != self.last_hash:
                        raise ValueError("financial journal changed outside this writer")
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("ab") as stream:
                    stream.write(canonical_json_bytes(transaction) + b"\n")
                    stream.flush()
                    os.fsync(stream.fileno())
        self._append_memory(transaction)

    def _validate_append(self, transaction: LedgerTransaction) -> None:
        prior = self._by_idempotency.get(transaction.idempotency_key)
        if prior is not None:
            if prior != transaction.transaction_id:
                raise ValueError("idempotency key reused for a different transaction")
            raise ValueError("transaction already exists")
        if transaction.ledger_sequence != len(self._transactions) + 1:
            raise ValueError("ledger sequence is not contiguous")
        if transaction.previous_record_hash != self.last_hash:
            raise ValueError("ledger journal hash-chain predecessor mismatch")
        payload = {
            "transaction_id": transaction.transaction_id,
            "transaction_type": transaction.transaction_type,
            "account_id": transaction.account_id,
            "event_id": transaction.event_id,
            "order_id": transaction.order_id,
            "fill_id": transaction.fill_id,
            "instrument_id": transaction.instrument_id,
            "timestamp_ns": transaction.timestamp_ns,
            "quantity_delta": transaction.quantity_delta,
            "cash_delta": transaction.cash_delta,
            "fee_amount": transaction.fee_amount,
            "cost_basis_delta": transaction.cost_basis_delta,
            "realized_pnl_delta": transaction.realized_pnl_delta,
            "source_reference": transaction.source_reference,
            "idempotency_key": transaction.idempotency_key,
            "ledger_sequence": transaction.ledger_sequence,
            "previous_state_digest": transaction.previous_state_digest,
            "resulting_state_digest": transaction.resulting_state_digest,
            "previous_record_hash": transaction.previous_record_hash,
            "correction_of_transaction_id": transaction.correction_of_transaction_id,
            "correction_reason": transaction.correction_reason,
        }
        if sha256(canonical_json_bytes(payload)).hexdigest() != transaction.record_hash:
            raise ValueError("ledger transaction record hash mismatch")

    def _append_memory(self, transaction: LedgerTransaction) -> None:
        self._transactions.append(transaction)
        self._by_idempotency[transaction.idempotency_key] = transaction.transaction_id

    def _read_file(self) -> tuple[LedgerTransaction, ...]:
        if self.path is None:
            return ()
        content = self.path.read_bytes()
        if content and not content.endswith(b"\n"):
            raise ValueError("financial journal has an incomplete trailing record")
        records: list[LedgerTransaction] = []
        for line_number, line in enumerate(content.splitlines(), start=1):
            try:
                raw = json.loads(line)
                record = LedgerTransaction(
                    transaction_id=raw["transaction_id"],
                    transaction_type=TransactionType(raw["transaction_type"]),
                    account_id=raw["account_id"],
                    event_id=raw["event_id"],
                    order_id=raw["order_id"],
                    fill_id=raw["fill_id"],
                    instrument_id=raw["instrument_id"],
                    timestamp_ns=TimestampNs(raw["timestamp_ns"]),
                    quantity_delta=Decimal(raw["quantity_delta"]),
                    cash_delta=Decimal(raw["cash_delta"]),
                    fee_amount=Decimal(raw["fee_amount"]),
                    cost_basis_delta=Decimal(raw["cost_basis_delta"]),
                    realized_pnl_delta=Decimal(raw["realized_pnl_delta"]),
                    source_reference=raw["source_reference"],
                    idempotency_key=raw["idempotency_key"],
                    ledger_sequence=raw["ledger_sequence"],
                    previous_state_digest=raw["previous_state_digest"],
                    resulting_state_digest=raw["resulting_state_digest"],
                    previous_record_hash=raw["previous_record_hash"],
                    record_hash=raw["record_hash"],
                    correction_of_transaction_id=raw.get("correction_of_transaction_id"),
                    correction_reason=raw.get("correction_reason"),
                )
                self._validate_append(record)
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise ValueError(f"invalid financial journal record at line {line_number}") from exc
            records.append(record)
            self._append_memory(record)
        return tuple(records)

    def _load(self) -> None:
        self._read_file()

    def snapshot(self) -> LedgerJournalSnapshot:
        return LedgerJournalSnapshot(1, self.transactions)

    @classmethod
    def restore(cls, snapshot: LedgerJournalSnapshot) -> LedgerJournal:
        if snapshot.schema_version != 1:
            raise ValueError("unsupported ledger journal snapshot version")
        journal = cls()
        for item in snapshot.transactions:
            journal._validate_append(item)
            journal._append_memory(item)
        return journal
