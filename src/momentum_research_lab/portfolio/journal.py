"""In-memory append-only financial journal with deterministic hash chaining."""

from dataclasses import dataclass
from hashlib import sha256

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
