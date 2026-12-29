"""Financial conservation and PnL reconciliation checks."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.errors import ReconciliationError
from momentum_research_lab.portfolio.journal import LedgerJournal
from momentum_research_lab.portfolio.ledger import LedgerState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    cash_nonnegative: bool
    inventory_nonnegative: bool
    cost_basis_consistent: bool
    nav_reconciled: bool
    pnl_reconciled: bool
    cash_ledger_reconciled: bool
    inventory_ledger_reconciled: bool
    fees_reconciled: bool
    realized_pnl_reconciled: bool
    cost_basis_ledger_reconciled: bool
    residual: Decimal

    @property
    def passed(self) -> bool:
        return all(
            (
                self.cash_nonnegative,
                self.inventory_nonnegative,
                self.cost_basis_consistent,
                self.nav_reconciled,
                self.pnl_reconciled,
                self.cash_ledger_reconciled,
                self.inventory_ledger_reconciled,
                self.fees_reconciled,
                self.realized_pnl_reconciled,
                self.cost_basis_ledger_reconciled,
            )
        )


def reconcile(
    account: PortfolioAccount,
    state: LedgerState,
    snapshot: AccountSnapshot,
    journal: LedgerJournal,
) -> ReconciliationResult:
    cash_ok = state.cash.available >= 0 and state.cash.reserved >= 0
    inventory_ok = all(p.quantity >= 0 for p in state.positions)
    basis_ok = all(
        (p.quantity == 0 and p.cost_basis == 0)
        or (p.quantity > 0 and p.cost_basis >= 0 and p.average_entry_cost is not None)
        for p in state.positions
    )
    with localcontext() as ctx:
        ctx.prec = 34
        expected_nav = state.cash.total + snapshot.inventory_value
        nav_residual = snapshot.nav.amount - expected_nav
        pnl_residual = (snapshot.nav.amount - account.initial_capital.amount) - (
            snapshot.realized_pnl + snapshot.unrealized_pnl
        )
        transactions = journal.transactions
        cash_from_ledger = sum(
            (item.cash_delta for item in transactions), Decimal(0)
        )
        inventory_from_ledger: dict[str, Decimal] = {}
        basis_from_ledger: dict[str, Decimal] = {}
        for item in transactions:
            if item.instrument_id is not None:
                inventory_from_ledger[item.instrument_id] = (
                    inventory_from_ledger.get(item.instrument_id, Decimal(0))
                    + item.quantity_delta
                )
                basis_from_ledger[item.instrument_id] = (
                    basis_from_ledger.get(item.instrument_id, Decimal(0))
                    + item.cost_basis_delta
                )
        inventory_from_state = {
            str(position.instrument_id): position.quantity for position in state.positions
        }
        basis_from_state = {
            str(position.instrument_id): position.cost_basis for position in state.positions
        }
        cash_ok_ledger = cash_from_ledger == state.cash.total
        inventory_ok_ledger = all(
            inventory_from_ledger.get(key, Decimal(0)) == value
            for key, value in inventory_from_state.items()
        ) and all(
            value == 0
            for key, value in inventory_from_ledger.items()
            if key not in inventory_from_state
        )
        basis_ok_ledger = all(
            basis_from_ledger.get(key, Decimal(0)) == value
            for key, value in basis_from_state.items()
        ) and all(
            value == 0
            for key, value in basis_from_ledger.items()
            if key not in basis_from_state
        )
        fees_ok = sum(
            (item.fee_amount for item in transactions), Decimal(0)
        ) == state.total_fees
        realized_ok = sum(
            (item.realized_pnl_delta for item in transactions), Decimal(0)
        ) == state.realized_pnl
        sequence_ok = state.ledger_sequence == len(transactions)
        result = ReconciliationResult(
            cash_ok,
            inventory_ok,
            basis_ok,
            nav_residual == 0,
            pnl_residual == 0,
            cash_ok_ledger and sequence_ok,
            inventory_ok_ledger,
            fees_ok,
            realized_ok,
            basis_ok_ledger,
            pnl_residual,
        )
    if not result.passed:
        raise ReconciliationError(f"account reconciliation failed: {result}")
    return result
