"""In-memory append-only financial journal with deterministic hash chaining."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.transactions import LedgerTransaction


@dataclass(frozen=True, slots=True)
class LedgerJournalSnapshot:
    schema_version: int
    transactions: tuple[LedgerTransaction, ...]


class LedgerJournal:
    def __init__(self) -> None:
        self._transactions: list[LedgerTransaction] = []
        self._by_idempotency: dict[str, str] = {}

    @property
    def transactions(self) -> tuple[LedgerTransaction, ...]:
        return tuple(self._transactions)

    @property
    def last_hash(self) -> str:
        return self._transactions[-1].record_hash if self._transactions else "0" * 64

    def append(self, transaction: LedgerTransaction) -> None:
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
        }
        if sha256(canonical_json_bytes(payload)).hexdigest() != transaction.record_hash:
            raise ValueError("ledger transaction record hash mismatch")
        self._transactions.append(transaction)
        self._by_idempotency[transaction.idempotency_key] = transaction.transaction_id

    def snapshot(self) -> LedgerJournalSnapshot:
        return LedgerJournalSnapshot(1, self.transactions)

    @classmethod
    def restore(cls, snapshot: LedgerJournalSnapshot) -> LedgerJournal:
        if snapshot.schema_version != 1:
            raise ValueError("unsupported ledger journal snapshot version")
        journal = cls()
        for item in snapshot.transactions:
            journal.append(item)
        return journal
