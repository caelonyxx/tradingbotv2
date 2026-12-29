"""Compose decomposed price adjustments and per-fill commission exactly once."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum
from hashlib import sha256
from typing import cast

from momentum_research_lab.domain.enums import OrderSide
from momentum_research_lab.domain.primitives import Currency, Price, Quantity
from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.execution.costs.base import (
    CostComponent,
    CostRateAssumption,
    CostStatus,
    PriceAdjustmentResult,
)
from momentum_research_lab.execution.costs.commission import BpsCommissionModel, CommissionModel
from momentum_research_lab.execution.costs.market_impact import (
    MarketImpactModel,
    NoMarketImpactAssumption,
)
from momentum_research_lab.execution.costs.slippage import (
    FixedAdverseSlippageModel,
    SlippageModel,
)
from momentum_research_lab.execution.costs.spread import SpreadModel, UnavailableSpreadModel


class ExecutionCostScenarioName(StrEnum):
    LOW_COST = "LOW_COST"
    BASELINE = "BASELINE"
    HIGH_COST = "HIGH_COST"
    STRESS = "STRESS"
    CUSTOM = "CUSTOM"


@dataclass(frozen=True, slots=True)
class ExecutionCostScenario:
    name: ExecutionCostScenarioName
    commission_bps: Decimal
    slippage_bps: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.name, ExecutionCostScenarioName):
            raise TypeError("scenario name must use ExecutionCostScenarioName")
        if not isinstance(self.commission_bps, Decimal) or not isinstance(
            self.slippage_bps, Decimal
        ):
            raise TypeError("scenario basis-point assumptions must use Decimal")
        if (
            not self.commission_bps.is_finite()
            or self.commission_bps < 0
            or not self.slippage_bps.is_finite()
            or self.slippage_bps < 0
            or self.slippage_bps >= Decimal("10000")
        ):
            raise ValueError("scenario cost assumptions are outside valid basis-point bounds")

    @classmethod
    def named(cls, name: ExecutionCostScenarioName | str) -> ExecutionCostScenario:
        scenario_name = ExecutionCostScenarioName(name)
        values = {
            ExecutionCostScenarioName.LOW_COST: (Decimal("5"), Decimal("2")),
            ExecutionCostScenarioName.BASELINE: (Decimal("10"), Decimal("5")),
            ExecutionCostScenarioName.HIGH_COST: (Decimal("20"), Decimal("10")),
            ExecutionCostScenarioName.STRESS: (Decimal("30"), Decimal("20")),
        }
        if scenario_name is ExecutionCostScenarioName.CUSTOM:
            raise ValueError("CUSTOM scenario requires explicit commission and slippage rates")
        commission_bps, slippage_bps = values[scenario_name]
        return cls(scenario_name, commission_bps, slippage_bps)

    @property
    def manifest_parameters(self) -> tuple[tuple[str, str], ...]:
        return (
            ("execution_cost_scenario", self.name.value),
            ("commission_bps_per_side", format(self.commission_bps, "f")),
            ("slippage_bps_per_side", format(self.slippage_bps, "f")),
        )

    @property
    def configuration_hash(self) -> str:
        payload = "|".join(f"{key}={value}" for key, value in self.manifest_parameters)
        return sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExecutionCostTerms:
    reference_price: Price
    fill_price: Price
    spread: CostComponent
    slippage: CostComponent
    market_impact: CostComponent
    commission: CostComponent
    total_adverse_rate_bps: Decimal
    model_id: str
    model_version: str
    scenario_id: str
    scenario_configuration_hash: str

    def __post_init__(self) -> None:
        if not self.total_adverse_rate_bps.is_finite() or self.total_adverse_rate_bps < 0:
            raise ValueError("total adverse cost rate must be finite and nonnegative")
        if (
            not self.model_id.strip()
            or not self.model_version.strip()
            or not self.scenario_id.strip()
        ):
            raise ValueError("execution cost model identity must be nonempty")
        if (
            len(self.scenario_configuration_hash) != 64
            or any(char not in "0123456789abcdef" for char in self.scenario_configuration_hash)
        ):
            raise ValueError("scenario configuration hash must be lowercase SHA-256")
        currencies = {
            self.spread.currency,
            self.slippage.currency,
            self.market_impact.currency,
            self.commission.currency,
        }
        if len(currencies) != 1:
            raise ValueError("all execution cost components must use one quote currency")
        modeled_rates = [
            cast(Decimal, component.rate_bps)
            for component in (self.spread, self.slippage, self.market_impact)
            if component.status in (CostStatus.ZERO, CostStatus.ESTIMATED)
        ]
        if sum(modeled_rates, Decimal(0)) != self.total_adverse_rate_bps:
            raise ValueError("total adverse rate must equal modeled component rates")
        if self.commission.status not in (CostStatus.ZERO, CostStatus.ESTIMATED):
            raise ValueError("commission must be modeled for every executed fill")


class ExecutionCostEngine:
    """Deterministic composition of enabled price costs and separate commission."""

    def __init__(
        self,
        commission_model: CommissionModel,
        slippage_model: SlippageModel,
        spread_model: SpreadModel,
        market_impact_model: MarketImpactModel,
        *,
        model_id: str = "DECOMPOSED_EXECUTION_COSTS",
        model_version: str = "1.0.0",
        scenario_id: str = "CUSTOM",
        scenario_configuration_hash: str | None = None,
    ) -> None:
        self.commission_model = commission_model
        self.slippage_model = slippage_model
        self.spread_model = spread_model
        self.market_impact_model = market_impact_model
        self.model_id = model_id
        self.model_version = model_version
        self.scenario_id = scenario_id
        if not model_id.strip() or not model_version.strip() or not scenario_id.strip():
            raise ValueError("composite cost model identity must be nonempty")
        if scenario_configuration_hash is None:
            commission_rate = getattr(commission_model, "rate_bps", None)
            slippage_rate = getattr(slippage_model, "rate_bps", None)
            spread_rate = getattr(spread_model, "rate_bps", None)
            impact_rate = getattr(market_impact_model, "rate_bps", None)
            payload = (
                f"{commission_model.model_id}:{commission_model.model_version}:"
                f"{commission_rate}|"
                f"{slippage_model.model_id}:{slippage_model.model_version}:"
                f"{slippage_rate}|"
                f"{spread_model.model_id}:{spread_model.model_version}:"
                f"{spread_rate}|"
                f"{market_impact_model.model_id}:{market_impact_model.model_version}:"
                f"{impact_rate}"
            )
            scenario_configuration_hash = sha256(payload.encode("utf-8")).hexdigest()
        if (
            len(scenario_configuration_hash) != 64
            or any(char not in "0123456789abcdef" for char in scenario_configuration_hash)
        ):
            raise ValueError("scenario configuration hash must be lowercase SHA-256")
        self.scenario_configuration_hash = scenario_configuration_hash

    @classmethod
    def from_execution_config(cls, config: ExecutionConfig) -> ExecutionCostEngine:
        scenario = ExecutionCostScenario(
            ExecutionCostScenarioName.CUSTOM,
            config.commission_bps,
            config.slippage_bps,
        )
        return cls(
            BpsCommissionModel(config.commission_bps),
            FixedAdverseSlippageModel(config.slippage_bps),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
            scenario_id=scenario.name.value,
            scenario_configuration_hash=scenario.configuration_hash,
        )

    @classmethod
    def from_scenario(cls, scenario: ExecutionCostScenario) -> ExecutionCostEngine:
        return cls(
            BpsCommissionModel(scenario.commission_bps),
            FixedAdverseSlippageModel(scenario.slippage_bps),
            UnavailableSpreadModel(),
            NoMarketImpactAssumption(),
            scenario_id=scenario.name.value,
            scenario_configuration_hash=scenario.configuration_hash,
        )

    @staticmethod
    def _component(
        assumption: CostRateAssumption,
        quantity: Quantity,
        reference_price: Price,
        currency: Currency,
    ) -> CostComponent:
        if assumption.status in (CostStatus.UNAVAILABLE, CostStatus.UNMODELED):
            amount = None
        elif assumption.status is CostStatus.NOT_APPLICABLE:
            amount = Decimal(0)
        else:
            assert assumption.rate_bps is not None
            with localcontext() as ctx:
                ctx.prec = 34
                amount = (
                    quantity.amount
                    * reference_price.amount
                    * assumption.rate_bps
                    / Decimal("10000")
                )
        return CostComponent(
            assumption.status,
            amount,
            currency,
            assumption.rate_bps,
            assumption.model_id,
            assumption.model_version,
        )

    @staticmethod
    def _validate_adjustment(
        result: PriceAdjustmentResult,
        quantity: Quantity,
        reference_price: Price,
        side: OrderSide,
    ) -> None:
        if result.reference_price_amount != reference_price.amount:
            raise ValueError("cost model changed the supplied reference price")
        if result.status in (
            CostStatus.UNAVAILABLE,
            CostStatus.UNMODELED,
            CostStatus.NOT_APPLICABLE,
            CostStatus.ZERO,
        ):
            if result.adjusted_price_amount != reference_price.amount:
                raise ValueError("inactive cost component cannot change fill price")
            return
        assert result.rate_bps is not None
        assert result.cost_amount is not None
        with localcontext() as ctx:
            ctx.prec = 34
            rate = result.rate_bps / Decimal("10000")
            sign = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
            expected_price = reference_price.amount * (Decimal(1) + sign * rate)
            expected_cost = (
                quantity.amount
                * reference_price.amount
                * result.rate_bps
                / Decimal("10000")
            )
        if result.adjusted_price_amount != expected_price or result.cost_amount != expected_cost:
            raise ValueError("cost model adjustment does not reconcile to its rate and quantity")

    def calculate_fill_terms(
        self,
        quantity: Quantity,
        reference_price: Price,
        side: OrderSide,
        currency: Currency,
    ) -> ExecutionCostTerms:
        if quantity.amount <= 0:
            raise ValueError("cost calculation requires positive executed quantity")
        spread_result = self.spread_model.adjust(quantity, reference_price, side)
        slippage_result = self.slippage_model.adjust(quantity, reference_price, side)
        impact_result = self.market_impact_model.adjust(quantity, reference_price, side)
        assumptions = (spread_result, slippage_result, impact_result)
        for result in assumptions:
            self._validate_adjustment(result, quantity, reference_price, side)
        rates = [
            cast(Decimal, item.rate_bps)
            for item in assumptions
            if item.status in (CostStatus.ZERO, CostStatus.ESTIMATED)
        ]
        with localcontext() as ctx:
            ctx.prec = 34
            total_rate = sum(rates, Decimal(0))
            sign = Decimal(1) if side is OrderSide.BUY else Decimal(-1)
            fill_amount = reference_price.amount * (
                Decimal(1) + sign * total_rate / Decimal("10000")
            )
        fill_price = Price(fill_amount)
        spread = self._component(
            CostRateAssumption(
                spread_result.status,
                spread_result.rate_bps,
                spread_result.model_id,
                spread_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        slippage = self._component(
            CostRateAssumption(
                slippage_result.status,
                slippage_result.rate_bps,
                slippage_result.model_id,
                slippage_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        impact = self._component(
            CostRateAssumption(
                impact_result.status,
                impact_result.rate_bps,
                impact_result.model_id,
                impact_result.model_version,
            ),
            quantity,
            reference_price,
            currency,
        )
        commission = self.commission_model.calculate(quantity, fill_price, currency)
        return ExecutionCostTerms(
            reference_price,
            fill_price,
            spread,
            slippage,
            impact,
            commission,
            total_rate,
            self.model_id,
            self.model_version,
            self.scenario_id,
            self.scenario_configuration_hash,
        )
