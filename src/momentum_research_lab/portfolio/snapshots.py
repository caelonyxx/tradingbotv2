"""Immutable account snapshots derived from ledger state and explicit valuation marks."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.portfolio import PortfolioSnapshot, Position
from momentum_research_lab.domain.primitives import Money, Price, TimestampNs
from momentum_research_lab.portfolio.account import PortfolioAccount
from momentum_research_lab.portfolio.cash import CashState
from momentum_research_lab.portfolio.ledger import LedgerState
from momentum_research_lab.portfolio.nav import calculate_nav
from momentum_research_lab.portfolio.positions import PositionState
from momentum_research_lab.portfolio.valuation import ValuationMark, ValuationMode, mark_positions


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    account_id: str
    timestamp_ns: TimestampNs
    cash: CashState
    positions: tuple[PositionState, ...]
    nav: Money
    inventory_value: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    total_fees: Decimal
    gross_exposure: Decimal | None
    net_exposure: Decimal | None
    cash_exposure: Decimal | None
    valuation_status: str
    ledger_sequence: int
    configuration_hash: str
    dataset_revision_references: tuple[str, ...]
    snapshot_schema_version: int = 1


def build_snapshot(
    account: PortfolioAccount,
    state: LedgerState,
    timestamp_ns: TimestampNs,
    marks: dict[InstrumentId, ValuationMark],
    *,
    mode: ValuationMode = ValuationMode.STRICT_VALUATION,
    dataset_revision_references: tuple[str, ...] = (),
) -> AccountSnapshot:
    positions = mark_positions(state.positions, marks, timestamp_ns, mode)
    nav_result = calculate_nav(state.cash, positions)
    with localcontext() as ctx:
        ctx.prec = 34
        unrealized = sum((p.unrealized_pnl or Decimal(0) for p in positions), Decimal(0))
    statuses = {p.valuation_status for p in positions if p.quantity > 0}
    valuation_status = "STALE_INDICATIVE" if "STALE_INDICATIVE" in statuses else "VALID"
    return AccountSnapshot(
        account.account_id,
        timestamp_ns,
        state.cash,
        positions,
        nav_result.nav,
        nav_result.inventory_value,
        state.realized_pnl,
        unrealized,
        state.total_fees,
        nav_result.gross_exposure,
        nav_result.net_exposure,
        nav_result.cash_exposure,
        valuation_status,
        state.ledger_sequence,
        account.configuration_hash,
        tuple(sorted(set(dataset_revision_references))),
    )


def to_domain_snapshot(snapshot: AccountSnapshot) -> PortfolioSnapshot:
    """Adapt the richer account snapshot to the accepted Stage 2 projection."""
    if snapshot.valuation_status != "VALID":
        raise ValueError("indicative valuation cannot be projected as a strict domain snapshot")
    if (
        snapshot.gross_exposure is None
        or snapshot.net_exposure is None
        or snapshot.cash_exposure is None
    ):
        raise ValueError("zero-NAV snapshot has no exposure percentages")
    positions = tuple(
        Position(
            item.instrument_id,
            item.quantity,
            None if item.average_entry_cost is None else Price(item.average_entry_cost),
            Money(item.market_value or Decimal(0), item.quote_currency),
            Money(item.realized_pnl, item.quote_currency),
            Money(item.unrealized_pnl or Decimal(0), item.quote_currency),
        )
        for item in snapshot.positions
    )
    return PortfolioSnapshot(
        snapshot.account_id,
        snapshot.timestamp_ns,
        (snapshot.cash.as_domain_balance(),),
        positions,
        snapshot.nav,
        snapshot.gross_exposure,
        snapshot.net_exposure,
        snapshot.cash.currency,
    )
