"""Pure state transition validation for the simulated OMS."""

from dataclasses import replace

from momentum_research_lab.execution.oms.order_records import OmsAction, OrderRecord, OrderState
from momentum_research_lab.execution.oms.transitions import next_state


def transition_order(
    order: OrderRecord,
    action: OmsAction,
    *,
    reason: str | None = None,
) -> OrderRecord:
    if action is OmsAction.FILL:
        raise ValueError("fill transitions require a validated fill record")
    if action is OmsAction.CANCEL_ACK and order.cancel_requested:
        return replace(order, state=OrderState.CANCELED, leaves_quantity=order.leaves_quantity)
    if action is OmsAction.CANCEL_REJECT:
        target = (
            OrderState.FILLED
            if order.leaves_quantity.amount == 0
            else (
                OrderState.PARTIALLY_FILLED
                if order.cumulative_filled_quantity.amount > 0
                else OrderState.ACKED
            )
        )
        return replace(order, state=target, cancel_requested=False)
    if action is OmsAction.REPLACE_REJECT:
        target = (
            OrderState.FILLED
            if order.leaves_quantity.amount == 0
            else (
                OrderState.PARTIALLY_FILLED
                if order.cumulative_filled_quantity.amount > 0
                else OrderState.ACKED
            )
        )
        return replace(order, state=target, pending_replace=None, prior_state=None)
    target = next_state(order.state, action, fully_filled=order.leaves_quantity.amount == 0)
    return replace(
        order,
        state=target,
        rejection_reason=reason if action is OmsAction.REJECT else order.rejection_reason,
        cancel_requested=action is OmsAction.CANCEL_REQUEST or order.cancel_requested,
    )
