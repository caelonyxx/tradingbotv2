"""Shared cost status, rate assumption and component value contracts."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.primitives import Currency


class CostStatus(StrEnum):
    ZERO = "ZERO"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNMODELED = "UNMODELED"
    ESTIMATED = "ESTIMATED"


@dataclass(frozen=True, slots=True)
class CostRateAssumption:
    status: CostStatus
    rate_bps: Decimal | None
    model_id: str
    model_version: str

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("cost model identity must be nonempty")
        if self.status in (CostStatus.ZERO, CostStatus.ESTIMATED):
            if self.rate_bps is None or not self.rate_bps.is_finite() or self.rate_bps < 0:
                raise ValueError("modeled cost rate must be finite and nonnegative")
            if self.status is CostStatus.ZERO and self.rate_bps != 0:
                raise ValueError("ZERO cost status requires a zero rate")
            if self.status is CostStatus.ESTIMATED and self.rate_bps == 0:
                raise ValueError("zero rate must use ZERO status")
        elif self.rate_bps is not None:
            raise ValueError("unavailable, unmodeled or not-applicable rate must be None")


@dataclass(frozen=True, slots=True)
class CostComponent:
    status: CostStatus
    amount: Decimal | None
    currency: Currency
    rate_bps: Decimal | None
    model_id: str
    model_version: str

    def __post_init__(self) -> None:
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("cost component model identity must be nonempty")
        if self.status in (CostStatus.ZERO, CostStatus.NOT_APPLICABLE):
            if self.amount != 0:
                raise ValueError("ZERO and NOT_APPLICABLE components require zero amount")
            if self.status is CostStatus.ZERO and self.rate_bps != 0:
                raise ValueError("ZERO component requires a zero rate")
            if self.status is CostStatus.NOT_APPLICABLE and self.rate_bps is not None:
                raise ValueError("NOT_APPLICABLE component cannot claim a rate")
        elif self.status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
            if self.amount is not None or self.rate_bps is not None:
                raise ValueError(
                    "unavailable and unmodeled components require None amount and rate"
                )
        elif (
            self.amount is None
            or not self.amount.is_finite()
            or self.amount < 0
            or self.rate_bps is None
            or not self.rate_bps.is_finite()
            or self.rate_bps <= 0
        ):
            raise ValueError(
                "estimated cost component requires finite positive rate and nonnegative amount"
            )


@dataclass(frozen=True, slots=True)
class PriceAdjustmentResult:
    status: CostStatus
    reference_price_amount: Decimal
    adjusted_price_amount: Decimal
    cost_amount: Decimal | None
    rate_bps: Decimal | None
    model_id: str
    model_version: str

    def __post_init__(self) -> None:
        if (
            not self.reference_price_amount.is_finite()
            or not self.adjusted_price_amount.is_finite()
            or self.reference_price_amount <= 0
            or self.adjusted_price_amount <= 0
        ):
            raise ValueError("price adjustment must preserve finite positive prices")
        if not self.model_id.strip() or not self.model_version.strip():
            raise ValueError("price adjustment model identity must be nonempty")
        if self.status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
            if self.cost_amount is not None or self.rate_bps is not None:
                raise ValueError("unavailable adjustment cannot fabricate a cost or rate")
            if self.adjusted_price_amount != self.reference_price_amount:
                raise ValueError("unavailable adjustment cannot change the reference price")
        elif self.status is CostStatus.NOT_APPLICABLE:
            if self.cost_amount != 0 or self.rate_bps is not None:
                raise ValueError("not-applicable adjustment requires zero cost and no rate")
            if self.adjusted_price_amount != self.reference_price_amount:
                raise ValueError("not-applicable adjustment cannot change the reference price")
        elif self.status is CostStatus.ZERO:
            if self.cost_amount != 0 or self.rate_bps != 0:
                raise ValueError("zero adjustment requires zero cost and rate")
            if self.adjusted_price_amount != self.reference_price_amount:
                raise ValueError("zero adjustment cannot change the reference price")
        elif (
            self.cost_amount is None
            or not self.cost_amount.is_finite()
            or self.cost_amount < 0
            or self.rate_bps is None
            or not self.rate_bps.is_finite()
            or self.rate_bps <= 0
        ):
            raise ValueError(
                "estimated adjustment requires finite positive rate and nonnegative cost"
            )
