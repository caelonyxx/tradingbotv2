"""Immutable append-only financial transaction records."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.primitives import TimestampNs


class TransactionType(StrEnum):
    INITIAL_CAPITAL = "INITIAL_CAPITAL"
    PURCHASE = "PURCHASE"
    SALE = "SALE"
    COMMISSION = "COMMISSION"
    CASH_RESERVATION = "CASH_RESERVATION"
    CASH_RELEASE = "CASH_RELEASE"
    VALUATION_UPDATE = "VALUATION_UPDATE"
    CORRECTION = "CORRECTION"


@dataclass(frozen=True, slots=True)
class LedgerTransaction:
    transaction_id: str
    transaction_type: TransactionType
    account_id: str
    event_id: str | None
    order_id: str | None
    fill_id: str | None
    instrument_id: str | None
    timestamp_ns: TimestampNs
    quantity_delta: Decimal
    cash_delta: Decimal
    fee_amount: Decimal
    cost_basis_delta: Decimal
    realized_pnl_delta: Decimal
    source_reference: str
    idempotency_key: str
    ledger_sequence: int
    previous_state_digest: str
    resulting_state_digest: str
    previous_record_hash: str
    record_hash: str

    def __post_init__(self) -> None:
        for name in (
            "transaction_id", "account_id", "source_reference", "idempotency_key"
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if self.ledger_sequence < 1:
            raise ValueError("ledger_sequence must be positive")
        decimal_fields = (
            "quantity_delta", "cash_delta", "fee_amount",
            "cost_basis_delta", "realized_pnl_delta",
        )
        for name in decimal_fields:
            if not getattr(self, name).is_finite():
                raise ValueError(f"{name} must be finite")
        if self.fee_amount < 0:
            raise ValueError("fee_amount must be nonnegative")
        digest_fields = (
            "transaction_id", "previous_state_digest", "resulting_state_digest",
            "previous_record_hash", "record_hash",
        )
        for name in digest_fields:
            value = getattr(self, name)
            if len(value) != 64 or any(ch not in "0123456789abcdef" for ch in value):
                raise ValueError(f"{name} must be lowercase SHA-256")
