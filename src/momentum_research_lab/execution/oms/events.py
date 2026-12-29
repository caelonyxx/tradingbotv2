"""Typed scheduler payloads for deterministic OMS events."""

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import OrderId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.orders import OrderIntent
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.execution.oms.fills import SimulatedFill
from momentum_research_lab.execution.oms.order_records import OmsAction, ReplaceRequest


@dataclass(frozen=True, slots=True)
class OmsEventPayload:
    action: OmsAction
    timestamp_ns: TimestampNs
    order_intent: OrderIntent | None = None
    order_id: OrderId | None = None
    reason: str | None = None
    simulated_fill: SimulatedFill | None = None
    instrument_identity: InstrumentIdentity | None = None
    replace_request: ReplaceRequest | None = None

    def __post_init__(self) -> None:
        if self.action is OmsAction.NEW and self.order_intent is None:
            raise ValueError("NEW OMS event requires an order intent")
        if self.action is OmsAction.FILL:
            if self.simulated_fill is None or self.instrument_identity is None:
                raise ValueError("FILL OMS event requires fill and instrument identity")
        if self.action not in (OmsAction.NEW, OmsAction.FILL) and self.order_id is None:
            raise ValueError("OMS lifecycle event requires order ID")
        if self.action in (OmsAction.REJECT, OmsAction.CANCEL_REJECT, OmsAction.REPLACE_REJECT):
            if self.reason is None or not self.reason.strip():
                raise ValueError("rejection event requires a reason")
        if self.action is OmsAction.REPLACE_REQUEST and self.replace_request is None:
            raise ValueError("replace request event requires replacement details")
