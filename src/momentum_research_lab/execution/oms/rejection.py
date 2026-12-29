"""Structured simulated order rejection taxonomy."""

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.identifiers import OrderId


class RejectionCode(StrEnum):
    INVALID_INSTRUMENT = "INVALID_INSTRUMENT"
    INACTIVE_INSTRUMENT = "INACTIVE_INSTRUMENT"
    UNKNOWN_HISTORICAL_CONSTRAINTS = "UNKNOWN_HISTORICAL_CONSTRAINTS"
    INVALID_QUANTITY_STEP = "INVALID_QUANTITY_STEP"
    BELOW_MINIMUM_QUANTITY = "BELOW_MINIMUM_QUANTITY"
    BELOW_MINIMUM_NOTIONAL = "BELOW_MINIMUM_NOTIONAL"
    INSUFFICIENT_CASH = "INSUFFICIENT_CASH"
    INSUFFICIENT_INVENTORY = "INSUFFICIENT_INVENTORY"
    INVALID_REFERENCE_PRICE = "INVALID_REFERENCE_PRICE"
    MISSING_OPEN_PRICE = "MISSING_OPEN_PRICE"
    INVALID_PROPOSAL = "INVALID_PROPOSAL"
    FUTURE_DATA_VIOLATION = "FUTURE_DATA_VIOLATION"
    EXPIRED_ORDER = "EXPIRED_ORDER"
    UNSUPPORTED_ORDER_TYPE = "UNSUPPORTED_ORDER_TYPE"
    INVALID_ACCOUNT_CURRENCY = "INVALID_ACCOUNT_CURRENCY"
    RECONCILIATION_FAILURE = "RECONCILIATION_FAILURE"


@dataclass(frozen=True, slots=True)
class OrderRejection:
    order_id: OrderId
    code: RejectionCode
    reason: str
    timestamp_ns: int
    original_request_digest: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("order rejection requires a reason")
        if self.timestamp_ns < 0:
            raise ValueError("rejection timestamp must be nonnegative")
        if len(self.original_request_digest) != 64:
            raise ValueError("original request digest must be SHA-256")
