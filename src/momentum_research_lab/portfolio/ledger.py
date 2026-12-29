"""Authoritative Decimal portfolio ledger; all fills are booked exactly once."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from hashlib import sha256

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import Fill
from momentum_research_lab.domain.primitives import Money, TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.cost_basis import purchase_cost_basis, sale_cost_basis
from momentum_research_lab.portfolio.errors import (
    DuplicateTransactionError,
    InsufficientCashError,
    InsufficientInventoryError,
    ReconciliationError,
)
from momentum_research_lab.portfolio.journal import LedgerJournal, LedgerJournalSnapshot
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.transactions import LedgerTransaction, TransactionType


@dataclass(frozen=True, slots=True)
class LedgerState:
    cash: CashState
    positions: tuple[PositionState, ...]
    realized_pnl: Decimal
    total_fees: Decimal
    ledger_sequence: int
    applied_fills: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.realized_pnl, Decimal) or not isinstance(self.total_fees, Decimal):
            raise TypeError("ledger PnL and fees must use Decimal")
        if not self.realized_pnl.is_finite() or not self.total_fees.is_finite():
            raise ValueError("ledger PnL and fees must be finite")
        if self.total_fees < 0 or self.ledger_sequence < 0:
            raise ValueError("ledger fees and sequence must be nonnegative")
        ids = tuple(str(item.instrument_id) for item in self.positions)
        if ids != tuple(sorted(set(ids))):
            raise ValueError("ledger positions must be unique and canonically ordered")
        fill_ids = tuple(item[0] for item in self.applied_fills)
        if len(fill_ids) != len(set(fill_ids)):
            raise ValueError("applied fill IDs must be unique")


@dataclass(frozen=True, slots=True)
class LedgerCheckpoint:
    schema_version: int
    account_id: str
    configuration_hash: str
    state: LedgerState
    journal: LedgerJournalSnapshot


class PortfolioLedger:
    """Single writer for simulated cash and inventory state."""

    def __init__(self, account: PortfolioAccount, journal: LedgerJournal | None = None) -> None:
        self.account = account
        self.journal = journal or LedgerJournal()
        self._state = LedgerState(
            CashState(account.account_currency, Decimal(0)),
            (),
            Decimal(0),
            Decimal(0),
            0,
            (),
        )
        self._fill_digests: dict[str, str] = {}
        if self.journal.transactions:
            raise ValueError("restoring a nonempty journal requires an explicit state snapshot")
        initial_state = replace(
            self._state,
            cash=CashState(account.account_currency, account.initial_capital.amount),
            ledger_sequence=1,
        )
        self._append_transaction(
            transaction_type=TransactionType.INITIAL_CAPITAL,
            timestamp_ns=account.creation_timestamp_ns,
            quantity_delta=Decimal(0),
            cash_delta=account.initial_capital.amount,
            fee_amount=Decimal(0),
            cost_basis_delta=Decimal(0),
            realized_pnl_delta=Decimal(0),
            source_reference="account-initialization",
            idempotency_key=f"initial:{account.account_id}",
            instrument_id=None,
            order_id=None,
            fill_id=None,
            event_id=None,
            next_state=initial_state,
        )
        self._state = initial_state

    @classmethod
    def restore(
        cls,
        account: PortfolioAccount,
        checkpoint: LedgerCheckpoint,
        journal: LedgerJournal | None = None,
    ) -> PortfolioLedger:
        if checkpoint.schema_version != 1:
            raise ValueError("unsupported portfolio ledger checkpoint version")
        account_mismatch = (
            checkpoint.account_id != account.account_id
            or checkpoint.configuration_hash != account.configuration_hash
        )
        if account_mismatch:
            raise ValueError("portfolio ledger checkpoint account/configuration mismatch")
        restored_journal = journal or LedgerJournal.restore(checkpoint.journal)
        if restored_journal.transactions != checkpoint.journal.transactions:
            raise ValueError("ledger journal does not match checkpoint journal")
        journal = restored_journal
        if not journal.transactions:
            raise ValueError("ledger checkpoint journal cannot be empty")
        if checkpoint.state.ledger_sequence != len(journal.transactions):
            raise ValueError("ledger checkpoint sequence does not match journal")
        final_digest = journal.transactions[-1].resulting_state_digest
        if final_digest != cls.state_digest(checkpoint.state):
            raise ValueError("ledger checkpoint state digest does not match journal")
        if any(item.account_id != account.account_id for item in journal.transactions):
            raise ValueError("ledger journal contains another account")
        instance = cls.__new__(cls)
        instance.account = account
        instance.journal = journal
        instance._state = checkpoint.state
        instance._fill_digests = dict(checkpoint.state.applied_fills)
        instance._verify_state_against_journal(checkpoint.state, journal.transactions)
        return instance

    def checkpoint(self) -> LedgerCheckpoint:
        return LedgerCheckpoint(
            1,
            self.account.account_id,
            self.account.configuration_hash,
            self._state,
            self.journal.snapshot(),
        )

    @property
    def state(self) -> LedgerState:
        return self._state

    @property
    def available_cash(self) -> Money:
        return Money(self._state.cash.available, self.account.account_currency)

    @property
    def total_cash(self) -> Money:
        return Money(self._state.cash.total, self.account.account_currency)

    def position(self, instrument_id: InstrumentId) -> PositionState | None:
        return next((p for p in self._state.positions if p.instrument_id == instrument_id), None)

    def reserve_cash(
        self,
        amount: Decimal,
        timestamp_ns: TimestampNs,
        *,
        source_reference: str,
        idempotency_key: str,
    ) -> LedgerTransaction:
        if not amount.is_finite() or amount <= 0:
            raise ValueError("cash reservation must be finite and positive")
        if amount > self._state.cash.available:
            raise InsufficientCashError("reservation exceeds available cash")
        with localcontext() as ctx:
            ctx.prec = 34
            next_cash = replace(
                self._state.cash,
                available=self._state.cash.available - amount,
                reserved=self._state.cash.reserved + amount,
            )
        next_state = replace(
            self._state,
            cash=next_cash,
            ledger_sequence=self._state.ledger_sequence + 1,
        )
        tx = self._append_transaction(
            transaction_type=TransactionType.CASH_RESERVATION,
            timestamp_ns=timestamp_ns,
            quantity_delta=Decimal(0),
            cash_delta=Decimal(0),
            fee_amount=Decimal(0),
            cost_basis_delta=Decimal(0),
            realized_pnl_delta=Decimal(0),
            source_reference=source_reference,
            idempotency_key=idempotency_key,
            instrument_id=None,
            order_id=None,
            fill_id=None,
            event_id=None,
            next_state=next_state,
        )
        self._state = next_state
        return tx

    def release_reserved_cash(
        self,
        amount: Decimal,
        timestamp_ns: TimestampNs,
        *,
        source_reference: str,
        idempotency_key: str,
    ) -> LedgerTransaction:
        if not amount.is_finite() or amount <= 0:
            raise ValueError("cash release must be finite and positive")
        if amount > self._state.cash.reserved:
            raise ValueError("cash release exceeds reserved balance")
        with localcontext() as ctx:
            ctx.prec = 34
            next_cash = replace(
                self._state.cash,
                available=self._state.cash.available + amount,
                reserved=self._state.cash.reserved - amount,
            )
        next_state = replace(
            self._state,
            cash=next_cash,
            ledger_sequence=self._state.ledger_sequence + 1,
        )
        tx = self._append_transaction(
            transaction_type=TransactionType.CASH_RELEASE,
            timestamp_ns=timestamp_ns,
            quantity_delta=Decimal(0),
            cash_delta=Decimal(0),
            fee_amount=Decimal(0),
            cost_basis_delta=Decimal(0),
            realized_pnl_delta=Decimal(0),
            source_reference=source_reference,
            idempotency_key=idempotency_key,
            instrument_id=None,
            order_id=None,
            fill_id=None,
            event_id=None,
            next_state=next_state,
        )
        self._state = next_state
        return tx

    def record_valuation_update(
        self,
        timestamp_ns: TimestampNs,
        *,
        source_reference: str,
        idempotency_key: str,
        event_id: str | None = None,
    ) -> LedgerTransaction:
        """Journal a valuation boundary without mutating financial balances."""
        next_state = replace(
            self._state,
            ledger_sequence=self._state.ledger_sequence + 1,
        )
        tx = self._append_transaction(
            transaction_type=TransactionType.VALUATION_UPDATE,
            timestamp_ns=timestamp_ns,
            quantity_delta=Decimal(0),
            cash_delta=Decimal(0),
            fee_amount=Decimal(0),
            cost_basis_delta=Decimal(0),
            realized_pnl_delta=Decimal(0),
            source_reference=source_reference,
            idempotency_key=idempotency_key,
            instrument_id=None,
            order_id=None,
            fill_id=None,
            event_id=event_id,
            next_state=next_state,
        )
        self._state = next_state
        return tx

    def apply_correction(
        self,
        original_transaction_id: str,
        *,
        reason: str,
        operator_source: str,
        timestamp_ns: TimestampNs,
        idempotency_key: str,
        cash_delta: Decimal = Decimal(0),
        realized_pnl_delta: Decimal = Decimal(0),
        identity: InstrumentIdentity | None = None,
        quantity_delta: Decimal = Decimal(0),
        cost_basis_delta: Decimal = Decimal(0),
        event_id: str | None = None,
    ) -> LedgerTransaction:
        """Append a traceable correction without overwriting the original transaction."""
        original_ids = {item.transaction_id for item in self.journal.transactions}
        if original_transaction_id not in original_ids:
            raise ValueError("correction references an unknown original transaction")
        if not reason.strip() or not operator_source.strip():
            raise ValueError("correction requires a reason and operator/system source")
        values = (cash_delta, realized_pnl_delta, quantity_delta, cost_basis_delta)
        if any(not value.is_finite() for value in values):
            raise ValueError("correction amounts must be finite")
        if identity is None and (quantity_delta != 0 or cost_basis_delta != 0):
            raise ValueError("position correction requires canonical instrument identity")
        with localcontext() as ctx:
            ctx.prec = 34
            available = self._state.cash.available + cash_delta
        if available < 0:
            raise InsufficientCashError("correction would create negative available cash")
        positions = {item.instrument_id: item for item in self._state.positions}
        if identity is not None:
            if identity.quote_currency != self.account.account_currency:
                raise ValueError("correction instrument quote currency must match account")
            old = positions.get(identity.instrument_id) or PositionState(
                identity.instrument_id,
                identity.venue_id,
                identity.base_currency,
                identity.quote_currency,
            )
            new_quantity = old.quantity + quantity_delta
            new_basis = old.cost_basis + cost_basis_delta
            if new_quantity < 0 or new_basis < 0:
                raise ValueError("correction would create negative inventory or cost basis")
            if new_quantity == 0 and new_basis != 0:
                raise ValueError("zero corrected inventory must have zero cost basis")
            positions[identity.instrument_id] = replace(
                old,
                quantity=new_quantity,
                cost_basis=new_basis,
                realized_pnl=old.realized_pnl + realized_pnl_delta,
            )
        next_state = LedgerState(
            replace(self._state.cash, available=available),
            tuple(positions[key] for key in sorted(positions, key=str)),
            self._state.realized_pnl + realized_pnl_delta,
            self._state.total_fees,
            self._state.ledger_sequence + 1,
            self._state.applied_fills,
        )
        tx = self._append_transaction(
            transaction_type=TransactionType.CORRECTION,
            timestamp_ns=timestamp_ns,
            quantity_delta=quantity_delta,
            cash_delta=cash_delta,
            fee_amount=Decimal(0),
            cost_basis_delta=cost_basis_delta,
            realized_pnl_delta=realized_pnl_delta,
            source_reference=operator_source,
            idempotency_key=idempotency_key,
            instrument_id=None if identity is None else str(identity.instrument_id),
            order_id=None,
            fill_id=None,
            event_id=event_id,
            next_state=next_state,
            correction_of_transaction_id=original_transaction_id,
            correction_reason=reason,
        )
        self._state = next_state
        return tx

    def apply_fill(
        self,
        fill: Fill,
        identity: InstrumentIdentity,
        *,
        source_reference: str,
        event_id: str | None = None,
    ) -> LedgerTransaction:
        """Book one unique simulated fill; conflicting duplicate IDs fail closed."""
        if self.account.status.value != "ACTIVE":
            raise ValueError("account is not active")
        if fill.instrument_id != identity.instrument_id:
            raise ValueError("fill and instrument identity do not match")
        if identity.quote_currency != self.account.account_currency:
            raise ValueError("instrument quote currency must equal account currency")
        if fill.fee_currency != self.account.account_currency:
            raise ValueError("fill commission currency must equal account currency")
        fill_digest = sha256(canonical_json_bytes(fill)).hexdigest()
        fill_key = str(fill.fill_id)
        prior = self._fill_digests.get(fill_key)
        if prior is not None:
            if prior != fill_digest:
                raise DuplicateTransactionError("fill ID was reused with conflicting content")
            raise DuplicateTransactionError("fill has already been applied")

        old = self.position(identity.instrument_id) or PositionState(
            identity.instrument_id,
            identity.venue_id,
            identity.base_currency,
            identity.quote_currency,
        )
        identity_mismatch = (
            old.venue_id != identity.venue_id
            or old.base_currency != identity.base_currency
            or old.quote_currency != identity.quote_currency
        )
        if identity_mismatch:
            raise ValueError("instrument identity changed for an existing position")

        with localcontext() as ctx:
            ctx.prec = 34
            gross = fill.fill_quantity.amount * fill.fill_price.amount
            fee = fill.fee
            if fill.side is OrderSide.BUY:
                debit = gross + fee
                if debit > self._state.cash.available:
                    raise InsufficientCashError("purchase exceeds available cash")
                result = purchase_cost_basis(
                    old.quantity,
                    old.cost_basis,
                    fill.fill_quantity.amount,
                    fill.fill_price.amount,
                    fee,
                )
                new_cash = replace(
                    self._state.cash,
                    available=self._state.cash.available - debit,
                )
                cash_delta = -debit
                quantity_delta = fill.fill_quantity.amount
                basis_delta = gross + fee
                realized_delta = Decimal(0)
                transaction_type = TransactionType.PURCHASE
            elif fill.side is OrderSide.SELL:
                if fill.fill_quantity.amount > old.quantity:
                    raise InsufficientInventoryError("sale exceeds available inventory")
                result = sale_cost_basis(
                    old.quantity,
                    old.cost_basis,
                    fill.fill_quantity.amount,
                    fill.fill_price.amount,
                    fee,
                )
                proceeds = gross - fee
                if proceeds < 0:
                    raise ValueError("sale commission exceeds gross proceeds")
                new_cash = replace(
                    self._state.cash,
                    available=self._state.cash.available + proceeds,
                )
                cash_delta = proceeds
                quantity_delta = -fill.fill_quantity.amount
                basis_delta = result.cost_basis - old.cost_basis
                realized_delta = result.realized_pnl_delta
                transaction_type = TransactionType.SALE
            else:
                raise ValueError("unsupported order side")

            new_position = replace(
                old,
                quantity=result.quantity,
                cost_basis=result.cost_basis,
                realized_pnl=old.realized_pnl + result.realized_pnl_delta,
            )
            positions = {p.instrument_id: p for p in self._state.positions}
            positions[identity.instrument_id] = new_position
            next_state = LedgerState(
                new_cash,
                tuple(positions[key] for key in sorted(positions, key=str)),
                self._state.realized_pnl + realized_delta,
                self._state.total_fees + fee,
                self._state.ledger_sequence + 1,
                self._state.applied_fills + ((fill_key, fill_digest),),
            )
            tx = self._append_transaction(
                transaction_type=transaction_type,
                timestamp_ns=fill.execution_ts_ns,
                quantity_delta=quantity_delta,
                cash_delta=cash_delta,
                fee_amount=fee,
                cost_basis_delta=basis_delta,
                realized_pnl_delta=realized_delta,
                source_reference=source_reference,
                idempotency_key=f"fill:{fill_key}",
                instrument_id=str(fill.instrument_id),
                order_id=str(fill.order_id),
                fill_id=fill_key,
                event_id=event_id,
                next_state=next_state,
            )
            self._state = next_state
            self._fill_digests[fill_key] = fill_digest
            return tx

    def _append_transaction(
        self,
        *,
        transaction_type: TransactionType,
        timestamp_ns: TimestampNs,
        quantity_delta: Decimal,
        cash_delta: Decimal,
        fee_amount: Decimal,
        cost_basis_delta: Decimal,
        realized_pnl_delta: Decimal,
        source_reference: str,
        idempotency_key: str,
        instrument_id: str | None,
        order_id: str | None,
        fill_id: str | None,
        event_id: str | None,
        next_state: LedgerState,
        correction_of_transaction_id: str | None = None,
        correction_reason: str | None = None,
    ) -> LedgerTransaction:
        previous_state_digest = self.state_digest(self._state)
        resulting_state_digest = self.state_digest(next_state)
        sequence = len(self.journal.transactions) + 1
        previous_record_hash = self.journal.last_hash
        payload = {
            "transaction_type": transaction_type,
            "account_id": self.account.account_id,
            "event_id": event_id,
            "order_id": order_id,
            "fill_id": fill_id,
            "instrument_id": instrument_id,
            "timestamp_ns": timestamp_ns,
            "quantity_delta": quantity_delta,
            "cash_delta": cash_delta,
            "fee_amount": fee_amount,
            "cost_basis_delta": cost_basis_delta,
            "realized_pnl_delta": realized_pnl_delta,
            "source_reference": source_reference,
            "idempotency_key": idempotency_key,
            "ledger_sequence": sequence,
            "previous_state_digest": previous_state_digest,
            "resulting_state_digest": resulting_state_digest,
            "previous_record_hash": previous_record_hash,
            "correction_of_transaction_id": correction_of_transaction_id,
            "correction_reason": correction_reason,
        }
        transaction_id = sha256(canonical_json_bytes(payload)).hexdigest()
        record_payload = {**payload, "transaction_id": transaction_id}
        record_hash = sha256(canonical_json_bytes(record_payload)).hexdigest()
        tx = LedgerTransaction(
            transaction_id,
            transaction_type,
            self.account.account_id,
            event_id,
            order_id,
            fill_id,
            instrument_id,
            timestamp_ns,
            quantity_delta,
            cash_delta,
            fee_amount,
            cost_basis_delta,
            realized_pnl_delta,
            source_reference,
            idempotency_key,
            sequence,
            previous_state_digest,
            resulting_state_digest,
            previous_record_hash,
            record_hash,
            correction_of_transaction_id,
            correction_reason,
        )
        self._verify_state_against_journal(
            next_state, self.journal.transactions + (tx,)
        )
        self.journal.append(tx)
        return tx

    @staticmethod
    def _verify_state_against_journal(
        state: LedgerState, transactions: tuple[LedgerTransaction, ...]
    ) -> None:
        with localcontext() as ctx:
            ctx.prec = 34
            if state.ledger_sequence != len(transactions):
                raise ReconciliationError("ledger sequence does not match journal length")
            cash_total = sum((item.cash_delta for item in transactions), Decimal(0))
            if cash_total != state.cash.total:
                raise ReconciliationError("cash balance does not reconcile to ledger journal")
            inventory: dict[str, Decimal] = {}
            cost_basis: dict[str, Decimal] = {}
            for item in transactions:
                if item.instrument_id is not None:
                    inventory[item.instrument_id] = (
                        inventory.get(item.instrument_id, Decimal(0)) + item.quantity_delta
                    )
                    cost_basis[item.instrument_id] = (
                        cost_basis.get(item.instrument_id, Decimal(0)) + item.cost_basis_delta
                    )
            position_ids = {str(position.instrument_id) for position in state.positions}
            for position in state.positions:
                key = str(position.instrument_id)
                if inventory.get(key, Decimal(0)) != position.quantity:
                    raise ReconciliationError("inventory does not reconcile to ledger journal")
                if cost_basis.get(key, Decimal(0)) != position.cost_basis:
                    raise ReconciliationError("cost basis does not reconcile to ledger journal")
            if any(value != 0 for key, value in inventory.items() if key not in position_ids):
                raise ReconciliationError("orphan inventory delta in ledger journal")
            if any(value != 0 for key, value in cost_basis.items() if key not in position_ids):
                raise ReconciliationError("orphan cost-basis delta in ledger journal")
            total_fees = sum((item.fee_amount for item in transactions), Decimal(0))
            if total_fees != state.total_fees:
                raise ReconciliationError("fees do not reconcile to ledger journal")
            realized = sum(
                (item.realized_pnl_delta for item in transactions), Decimal(0)
            )
            if realized != state.realized_pnl:
                raise ReconciliationError("realized PnL does not reconcile to ledger journal")

    @staticmethod
    def state_digest(state: LedgerState) -> str:
        return sha256(canonical_json_bytes(state)).hexdigest()
