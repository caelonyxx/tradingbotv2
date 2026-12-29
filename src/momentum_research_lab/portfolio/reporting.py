"""Small immutable account-report projection."""

from dataclasses import dataclass
from decimal import Decimal

from momentum_research_lab.portfolio.snapshots import AccountSnapshot


@dataclass(frozen=True, slots=True)
class AccountReport:
    account_id: str
    nav: Decimal
    cash: Decimal
    inventory_value: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal
    position_count: int
    valuation_status: str


def account_report(snapshot: AccountSnapshot) -> AccountReport:
    return AccountReport(
        snapshot.account_id,
        snapshot.nav.amount,
        snapshot.cash.total,
        snapshot.inventory_value,
        snapshot.realized_pnl,
        snapshot.unrealized_pnl,
        snapshot.total_fees,
        sum(1 for p in snapshot.positions if p.quantity > 0),
        snapshot.valuation_status,
    )
