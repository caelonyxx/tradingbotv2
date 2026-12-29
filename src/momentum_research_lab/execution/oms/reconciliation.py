"""Exact OMS-to-ledger fill, cash, fee, inventory, and realized-PnL reconciliation."""

from dataclasses import dataclass
from decimal import Decimal, localcontext

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.execution.oms.fills import SimulatedFill
from momentum_research_lab.execution.oms.idempotency import FillIdempotency
from momentum_research_lab.execution.oms.order_records import OrderRecord
from momentum_research_lab.portfolio.cost_basis import purchase_cost_basis, sale_cost_basis
from momentum_research_lab.portfolio.ledger import PortfolioLedger


@dataclass(frozen=True, slots=True)
class OmsReconciliation:
    order_count: int
    fill_count: int
    quantity_mismatches: tuple[str, ...]
    missing_order_fills: tuple[str, ...]
    ledger_fill_mismatches: tuple[str, ...] = ()
    cash_residual: Decimal = Decimal(0)
    fee_residual: Decimal = Decimal(0)
    inventory_residuals: tuple[tuple[str, Decimal], ...] = ()
    pnl_residual: Decimal = Decimal(0)

    @property
    def passed(self) -> bool:
        return (
            not self.quantity_mismatches
            and not self.missing_order_fills
            and not self.ledger_fill_mismatches
            and self.cash_residual == 0
            and self.fee_residual == 0
            and not any(value != 0 for _, value in self.inventory_residuals)
            and self.pnl_residual == 0
        )


def reconcile_orders(
    orders: tuple[OrderRecord, ...],
    fills: tuple[SimulatedFill, ...],
    ledger: PortfolioLedger | None = None,
) -> OmsReconciliation:
    by_order: dict[str, Decimal] = {}
    expected_inventory: dict[str, Decimal] = {}
    expected_cash_delta = Decimal(0)
    expected_fees = Decimal(0)
    fill_by_id: dict[str, SimulatedFill] = {}
    for item in fills:
        fill = item.fill
        fill_id = str(fill.fill_id)
        if fill_id in fill_by_id:
            raise ValueError("OMS reconciliation received duplicate fill IDs")
        fill_by_id[fill_id] = item
        key = str(fill.order_id)
        by_order[key] = by_order.get(key, Decimal(0)) + fill.fill_quantity.amount
        instrument = str(fill.instrument_id)
        direction = Decimal(1) if fill.side is OrderSide.BUY else Decimal(-1)
        expected_inventory[instrument] = (
            expected_inventory.get(instrument, Decimal(0)) + direction * fill.fill_quantity.amount
        )
        gross = fill.fill_quantity.amount * fill.fill_price.amount
        cash_delta = -(gross + fill.fee) if fill.side is OrderSide.BUY else gross - fill.fee
        expected_cash_delta += cash_delta
        expected_fees += fill.fee

    mismatches: list[str] = []
    missing: list[str] = []
    for order in orders:
        key = str(order.order_id)
        applied = by_order.get(key, Decimal(0))
        if applied != order.cumulative_filled_quantity.amount:
            mismatches.append(key)
        if order.cumulative_filled_quantity.amount > 0 and applied == 0:
            missing.append(key)

    ledger_mismatches: list[str] = []
    cash_residual = Decimal(0)
    fee_residual = Decimal(0)
    pnl_residual = Decimal(0)
    inventory_residuals: list[tuple[str, Decimal]] = []
    if ledger is not None:
        ledger_digests = dict(ledger.state.applied_fills)
        oms_digests = {
            fill_id: FillIdempotency.digest(item.fill)
            for fill_id, item in fill_by_id.items()
        }
        for fill_id in sorted(set(ledger_digests) | set(oms_digests)):
            if ledger_digests.get(fill_id) != oms_digests.get(fill_id):
                ledger_mismatches.append(fill_id)
        with localcontext() as ctx:
            ctx.prec = 34
            expected_cash = ledger.account.initial_capital.amount + expected_cash_delta
            cash_residual = ledger.state.cash.total - expected_cash
            fee_residual = ledger.state.total_fees - expected_fees
            actual_inventory = {
                str(item.instrument_id): item.quantity for item in ledger.state.positions
            }
            for instrument in sorted(set(expected_inventory) | set(actual_inventory)):
                residual = actual_inventory.get(instrument, Decimal(0)) - expected_inventory.get(
                    instrument, Decimal(0)
                )
                if residual != 0:
                    inventory_residuals.append((instrument, residual))

            ordered_ids = [fill_id for fill_id, _ in ledger.state.applied_fills]
            ordered_ids.extend(sorted(set(fill_by_id) - set(ordered_ids)))
            quantities: dict[str, Decimal] = {}
            bases: dict[str, Decimal] = {}
            expected_realized = Decimal(0)
            for fill_id in ordered_ids:
                item = fill_by_id.get(fill_id)
                if item is None:
                    continue
                fill = item.fill
                instrument = str(fill.instrument_id)
                old_quantity = quantities.get(instrument, Decimal(0))
                old_basis = bases.get(instrument, Decimal(0))
                if fill.side is OrderSide.BUY:
                    result = purchase_cost_basis(
                        old_quantity,
                        old_basis,
                        fill.fill_quantity.amount,
                        fill.fill_price.amount,
                        fill.fee,
                    )
                else:
                    result = sale_cost_basis(
                        old_quantity,
                        old_basis,
                        fill.fill_quantity.amount,
                        fill.fill_price.amount,
                        fill.fee,
                    )
                quantities[instrument] = result.quantity
                bases[instrument] = result.cost_basis
                expected_realized += result.realized_pnl_delta
            pnl_residual = ledger.state.realized_pnl - expected_realized

    return OmsReconciliation(
        len(orders),
        len(fills),
        tuple(sorted(mismatches)),
        tuple(sorted(missing)),
        tuple(ledger_mismatches),
        cash_residual,
        fee_residual,
        tuple(inventory_residuals),
        pnl_residual,
    )
