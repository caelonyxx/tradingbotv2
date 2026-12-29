"""Versioned order lifecycle transition table."""

from momentum_research_lab.execution.oms.order_records import OmsAction, OrderState

TRANSITIONS: dict[tuple[OrderState, OmsAction], OrderState] = {
    (OrderState.NEW_PENDING, OmsAction.VALIDATED): OrderState.ACKED,
    (OrderState.NEW_PENDING, OmsAction.REJECT): OrderState.REJECTED,
    (OrderState.ACKED, OmsAction.REJECT): OrderState.REJECTED,
    (OrderState.PARTIALLY_FILLED, OmsAction.REJECT): OrderState.REJECTED,
    (OrderState.CANCEL_PENDING, OmsAction.REJECT): OrderState.REJECTED,
    (OrderState.REPLACE_PENDING, OmsAction.REJECT): OrderState.REJECTED,
    (OrderState.NEW_PENDING, OmsAction.EXPIRE): OrderState.EXPIRED,
    (OrderState.ACKED, OmsAction.FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.ACKED, OmsAction.CANCEL_REQUEST): OrderState.CANCEL_PENDING,
    (OrderState.ACKED, OmsAction.REPLACE_REQUEST): OrderState.REPLACE_PENDING,
    (OrderState.ACKED, OmsAction.EXPIRE): OrderState.EXPIRED,
    (OrderState.PARTIALLY_FILLED, OmsAction.FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.PARTIALLY_FILLED, OmsAction.CANCEL_REQUEST): OrderState.CANCEL_PENDING,
    (OrderState.PARTIALLY_FILLED, OmsAction.REPLACE_REQUEST): OrderState.REPLACE_PENDING,
    (OrderState.PARTIALLY_FILLED, OmsAction.EXPIRE): OrderState.EXPIRED,
    (OrderState.CANCEL_PENDING, OmsAction.FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.CANCEL_PENDING, OmsAction.CANCEL_ACK): OrderState.CANCELED,
    (OrderState.CANCEL_PENDING, OmsAction.CANCEL_REJECT): OrderState.PARTIALLY_FILLED,
    (OrderState.REPLACE_PENDING, OmsAction.FILL): OrderState.PARTIALLY_FILLED,
    (OrderState.REPLACE_PENDING, OmsAction.REPLACE_ACK): OrderState.ACKED,
    (OrderState.REPLACE_PENDING, OmsAction.REPLACE_REJECT): OrderState.PARTIALLY_FILLED,
}


def next_state(current: OrderState, action: OmsAction, *, fully_filled: bool = False) -> OrderState:
    if current in {
        OrderState.FILLED,
        OrderState.CANCELED,
        OrderState.REJECTED,
        OrderState.EXPIRED,
    }:
        return current
    if action is OmsAction.FILL and fully_filled:
        return OrderState.FILLED
    if action is OmsAction.CANCEL_REJECT and current is OrderState.CANCEL_PENDING:
        return OrderState.ACKED if not fully_filled else OrderState.FILLED
    if action is OmsAction.REPLACE_REJECT and current is OrderState.REPLACE_PENDING:
        return OrderState.ACKED if not fully_filled else OrderState.FILLED
    try:
        return TRANSITIONS[(current, action)]
    except KeyError as exc:
        raise ValueError(f"invalid OMS transition: {current.value} + {action.value}") from exc
