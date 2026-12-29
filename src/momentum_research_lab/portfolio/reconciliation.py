"""Financial conservation and PnL reconciliation checks."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.ledger import LedgerState
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.portfolio.errors import ReconciliationError


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    cash_nonnegative: bool
    inventory_nonnegative: bool
    cost_basis_consistent: bool
    nav_reconciled: bool
    pnl_reconciled: bool
    residual: Decimal

    @property
    def passed(self) -> bool:
        return all((self.cash_nonnegative, self.inventory_nonnegative, self.cost_basis_consistent, self.nav_reconciled, self.pnl_reconciled))


def reconcile(account: PortfolioAccount, state: LedgerState, snapshot: AccountSnapshot) -> ReconciliationResult:
    cash_ok = state.cash.available >= 0 and state.cash.reserved >= 0
    inventory_ok = all(p.quantity >= 0 for p in state.positions)
    basis_ok = all(
        (p.quantity == 0 and p.cost_basis == 0) or
        (p.quantity > 0 and p.cost_basis >= 0 and p.average_entry_cost is not None)
        for p in state.positions
    )
    with localcontext() as ctx:
        ctx.prec = 34
        expected_nav = state.cash.total + snapshot.inventory_value
        nav_residual = snapshot.nav.amount - expected_nav
        pnl_residual = (snapshot.nav.amount - account.initial_capital.amount) - (snapshot.realized_pnl + snapshot.unrealized_pnl)
    result = ReconciliationResult(cash_ok, inventory_ok, basis_ok, nav_residual == 0, pnl_residual == 0, pnl_residual)
    if not result.passed:
        raise ReconciliationError(f"account reconciliation failed: {result}")
    return result
