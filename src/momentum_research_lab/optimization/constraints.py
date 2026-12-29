"""Declarative portfolio constraints with deterministic, fail-closed evaluation."""

from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum

from momentum_research_lab.domain.enums import SignalDirection
from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


class ConstraintCategory(StrEnum):
    INSTRUMENT_WEIGHT = "INSTRUMENT_WEIGHT"
    LONG_ONLY = "LONG_ONLY"
    GROSS_EXPOSURE = "GROSS_EXPOSURE"
    NET_EXPOSURE = "NET_EXPOSURE"
    GROUP_EXPOSURE = "GROUP_EXPOSURE"
    TURNOVER = "TURNOVER"
    TRANSACTION_COST = "TRANSACTION_COST"
    INSTRUMENT_TRANSACTION_COST = "INSTRUMENT_TRANSACTION_COST"
    LIQUIDITY = "LIQUIDITY"
    CASH_BALANCE = "CASH_BALANCE"
    CASH_FEASIBILITY = "CASH_FEASIBILITY"
    MIN_POSITIONS = "MIN_POSITIONS"
    FULLY_INVESTED = "FULLY_INVESTED"


class ConstraintSeverity(StrEnum):
    INFORMATIONAL = "INFORMATIONAL"
    WARNING = "WARNING"
    HARD = "HARD"
    FATAL = "FATAL"


class ConstraintStatus(StrEnum):
    SATISFIED = "SATISFIED"
    VIOLATED = "VIOLATED"
    INFEASIBLE = "INFEASIBLE"
    MISSING_REQUIRED_INFORMATION = "MISSING_REQUIRED_INFORMATION"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    EVALUATION_FAILURE = "EVALUATION_FAILURE"


class ConstraintOutcome(StrEnum):
    SATISFIED = "SATISFIED"
    VIOLATED = "VIOLATED"
    INFEASIBLE = "INFEASIBLE"
    MISSING_REQUIRED_INFORMATION = "MISSING_REQUIRED_INFORMATION"
    EVALUATION_FAILURE = "EVALUATION_FAILURE"
    NO_ALLOCATION = "NO_ALLOCATION"


class TurnoverConvention(StrEnum):
    GROSS_L1 = "GROSS_L1"
    ONE_WAY_HALF_L1 = "ONE_WAY_HALF_L1"


class ConstraintUnit(StrEnum):
    """Physical or mathematical dimension associated with a rule threshold."""

    PORTFOLIO_WEIGHT = "PORTFOLIO_WEIGHT"
    CURRENCY_AMOUNT = "CURRENCY_AMOUNT"
    COUNT = "COUNT"


@dataclass(frozen=True, slots=True)
class ConstraintRule:
    """One declarative rule with an explicit, serializable mathematical definition."""

    constraint_id: str
    category: ConstraintCategory
    scope: tuple[InstrumentId, ...] = ()
    threshold: Decimal | None = None
    minimum: Decimal | None = None
    maximum: Decimal | None = None
    severity: ConstraintSeverity = ConstraintSeverity.HARD
    enabled: bool = True
    definition: str = ""
    unit: ConstraintUnit | None = None
    currency: Currency | None = None

    def __post_init__(self) -> None:
        if not self.constraint_id.strip():
            raise ValueError("constraint_id must be nonempty")
        expected_units = {
            ConstraintCategory.INSTRUMENT_WEIGHT: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.GROSS_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.NET_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.GROUP_EXPOSURE: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.TURNOVER: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.FULLY_INVESTED: ConstraintUnit.PORTFOLIO_WEIGHT,
            ConstraintCategory.TRANSACTION_COST: ConstraintUnit.CURRENCY_AMOUNT,
            ConstraintCategory.INSTRUMENT_TRANSACTION_COST: ConstraintUnit.CURRENCY_AMOUNT,
            ConstraintCategory.LIQUIDITY: ConstraintUnit.CURRENCY_AMOUNT,
            ConstraintCategory.CASH_BALANCE: ConstraintUnit.CURRENCY_AMOUNT,
            ConstraintCategory.CASH_FEASIBILITY: ConstraintUnit.CURRENCY_AMOUNT,
            ConstraintCategory.MIN_POSITIONS: ConstraintUnit.COUNT,
        }
        expected_unit = expected_units.get(self.category)
        if expected_unit is None:
            if self.unit is not None or self.currency is not None:
                raise ValueError("long-only rule does not accept a threshold unit or currency")
        elif self.unit is not expected_unit:
            raise ValueError(
                f"{self.category.value} requires unit {expected_unit.value}"
            )
        if expected_unit is ConstraintUnit.CURRENCY_AMOUNT and self.currency is None:
            raise ValueError(f"{self.category.value} requires an explicit currency")
        if expected_unit is not ConstraintUnit.CURRENCY_AMOUNT and self.currency is not None:
            raise ValueError(f"{self.category.value} must not specify a currency")
        if not self.definition.strip():
            definitions = {
                ConstraintCategory.INSTRUMENT_WEIGHT: "minimum_i <= abs(w_i) <= maximum_i",
                ConstraintCategory.LONG_ONLY: "w_i >= 0 for every instrument i",
                ConstraintCategory.GROSS_EXPOSURE: "sum_i(abs(w_i)) <= threshold",
                ConstraintCategory.NET_EXPOSURE: "abs(sum_i(w_i)) <= threshold",
                ConstraintCategory.GROUP_EXPOSURE: "sum_{i in scope}(abs(w_i)) <= threshold",
                ConstraintCategory.TURNOVER: "configured_turnover_norm(w, w_current) <= threshold",
                ConstraintCategory.TRANSACTION_COST: "estimated_transition_cost <= threshold",
                ConstraintCategory.INSTRUMENT_TRANSACTION_COST: (
                    "estimated_instrument_cost_i <= threshold_i"
                ),
                ConstraintCategory.LIQUIDITY: (
                    "trade_notional_i <= min(rule_cap, supplied_capacity_i)"
                ),
                ConstraintCategory.CASH_BALANCE: "available_cash >= threshold",
                ConstraintCategory.CASH_FEASIBILITY: "post_transition_cash >= configured_reserve",
                ConstraintCategory.MIN_POSITIONS: (
                    "count(valid_LONG_and_nonzero_weight) >= threshold"
                ),
                ConstraintCategory.FULLY_INVESTED: (
                    "sum_i(w_i) == configured_target_within_tolerance"
                ),
            }
            object.__setattr__(self, "definition", definitions[self.category])
        if len(self.scope) != len(set(self.scope)):
            raise ValueError("constraint scope must not contain duplicate instruments")
        object.__setattr__(self, "scope", tuple(sorted(self.scope, key=str)))
        for name in ("threshold", "minimum", "maximum"):
            value = getattr(self, name)
            if value is not None and (not value.is_finite() or value < 0):
                raise ValueError(f"{name} must be finite and nonnegative")
        if self.minimum is not None and self.maximum is not None:
            if self.minimum > self.maximum:
                raise ValueError("minimum constraint weight exceeds maximum")
        if self.category is ConstraintCategory.MIN_POSITIONS and self.threshold is not None:
            if self.threshold != self.threshold.to_integral_value():
                raise ValueError("minimum positions threshold must be an integer")
        if self.category is ConstraintCategory.INSTRUMENT_WEIGHT:
            if len(self.scope) != 1 or self.minimum is None and self.maximum is None:
                raise ValueError("instrument-weight rule requires one instrument and a bound")
            if self.threshold is not None:
                raise ValueError("instrument-weight rules use minimum/maximum, not threshold")
        elif self.category is ConstraintCategory.LONG_ONLY:
            if self.threshold is not None or self.minimum is not None or self.maximum is not None:
                raise ValueError("long-only rule does not accept numeric bounds")
        elif self.category in (
            ConstraintCategory.GROSS_EXPOSURE,
            ConstraintCategory.NET_EXPOSURE,
            ConstraintCategory.TURNOVER,
            ConstraintCategory.TRANSACTION_COST,
            ConstraintCategory.CASH_BALANCE,
            ConstraintCategory.CASH_FEASIBILITY,
            ConstraintCategory.MIN_POSITIONS,
            ConstraintCategory.FULLY_INVESTED,
        ):
            if self.threshold is None:
                raise ValueError(f"{self.category.value} rule requires a threshold")
        elif self.category in (
            ConstraintCategory.GROUP_EXPOSURE,
            ConstraintCategory.LIQUIDITY,
            ConstraintCategory.INSTRUMENT_TRANSACTION_COST,
        ):
            if not self.scope or self.threshold is None:
                raise ValueError(f"{self.category.value} rule requires scope and threshold")
            if (
                self.category is ConstraintCategory.INSTRUMENT_TRANSACTION_COST
                and len(self.scope) != 1
            ):
                raise ValueError("instrument transaction-cost rule requires one instrument")


@dataclass(frozen=True, slots=True)
class ConstraintConfiguration:
    """Immutable, versioned collection of portfolio rules."""

    policy_version: str
    rules: tuple[ConstraintRule, ...]
    turnover_convention: TurnoverConvention = TurnoverConvention.GROSS_L1
    numeric_tolerance: Decimal = Decimal("1e-12")

    def __post_init__(self) -> None:
        if not self.policy_version.strip():
            raise ValueError("policy_version must be nonempty")
        ids = tuple(rule.constraint_id for rule in self.rules)
        if len(ids) != len(set(ids)):
            raise ValueError("constraint identifiers must be unique")
        object.__setattr__(
            self, "rules", tuple(sorted(self.rules, key=lambda rule: rule.constraint_id))
        )
        if not self.numeric_tolerance.is_finite() or self.numeric_tolerance < 0:
            raise ValueError("numeric_tolerance must be finite and nonnegative")


@dataclass(frozen=True, slots=True)
class InstrumentEligibility:
    """Stage 1 precedence: only valid LONG instruments may receive nonzero weight."""

    instrument_id: InstrumentId
    valid: bool
    signal_direction: SignalDirection | None
    reason_code: str | None = None
    reason: str | None = None
    source_decision_id: str | None = None
    source_feature_result_id: str | None = None
    source_exclusion_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.valid:
            if self.signal_direction is None:
                raise ValueError("valid instrument requires an explicit signal direction")
            if self.reason_code is not None or self.reason is not None:
                raise ValueError("valid instrument cannot carry an invalidity reason")
        elif self.signal_direction is not None:
            raise ValueError("invalid instrument cannot carry a signal direction")
        elif not self.reason_code or not self.reason or not self.reason.strip():
            raise ValueError("invalid instrument requires a structured reason")
        for reference in (self.source_decision_id, self.source_feature_result_id):
            if reference is not None and (
                len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference)
            ):
                raise ValueError("Stage 5 provenance references must be lowercase SHA-256")
        if self.source_exclusion_refs != tuple(sorted(set(self.source_exclusion_refs))):
            raise ValueError(
                "exclusion provenance references must be unique and canonically ordered"
            )
        if any(
            len(reference) != 64 or any(char not in "0123456789abcdef" for char in reference)
            for reference in self.source_exclusion_refs
        ):
            raise ValueError("exclusion provenance references must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class AllocationWeight:
    instrument_id: InstrumentId
    weight: Decimal

    def __post_init__(self) -> None:
        if not self.weight.is_finite():
            raise ValueError("allocation weight must be finite")


@dataclass(frozen=True, slots=True)
class LiquidityCapacity:
    instrument_id: InstrumentId
    maximum_trade_notional: Money
    participation_limit: Decimal
    observation_window: str
    observed_at: TimestampNs
    source_reference: str
    available_at: TimestampNs
    source_revision_id: str

    def __post_init__(self) -> None:
        if self.maximum_trade_notional.amount < 0:
            raise ValueError("liquidity capacity must be nonnegative")
        if not self.participation_limit.is_finite() or not 0 <= self.participation_limit <= 1:
            raise ValueError("liquidity participation limit must be between zero and one")
        if not self.observation_window.strip() or not self.source_reference.strip():
            raise ValueError("liquidity capacity requires observation-window and source provenance")
        if self.available_at.value < self.observed_at.value:
            raise ValueError("liquidity capacity availability cannot precede its observation")
        if len(self.source_revision_id) != 64 or any(
            char not in "0123456789abcdef" for char in self.source_revision_id
        ):
            raise ValueError("liquidity source revision ID must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class InstrumentTransitionCost:
    instrument_id: InstrumentId
    amount: Money

    def __post_init__(self) -> None:
        if self.amount.amount < 0:
            raise ValueError("instrument transition cost must be nonnegative")


@dataclass(frozen=True, slots=True)
class TransitionCostEstimate:
    amount: Money
    model_id: str
    model_version: str
    scenario_id: str
    configuration_hash: str
    instrument_costs: tuple[InstrumentTransitionCost, ...] = ()

    def __post_init__(self) -> None:
        if self.amount.amount < 0:
            raise ValueError("estimated transition cost must be nonnegative")
        instrument_ids = tuple(item.instrument_id for item in self.instrument_costs)
        if len(instrument_ids) != len(set(instrument_ids)):
            raise ValueError("instrument transition costs must have unique instrument IDs")
        object.__setattr__(
            self,
            "instrument_costs",
            tuple(sorted(self.instrument_costs, key=lambda item: str(item.instrument_id))),
        )
        if any(item.amount.currency != self.amount.currency for item in self.instrument_costs):
            raise ValueError("instrument transition cost currencies must match total estimate")
        if (
            self.instrument_costs
            and sum((item.amount.amount for item in self.instrument_costs), Decimal(0))
            != self.amount.amount
        ):
            raise ValueError("instrument transition costs must reconcile to total estimate")
        if (
            not self.model_id.strip()
            or not self.model_version.strip()
            or not self.scenario_id.strip()
        ):
            raise ValueError("transition cost model and scenario identities must be nonempty")
        if len(self.configuration_hash) != 64 or any(
            char not in "0123456789abcdef" for char in self.configuration_hash
        ):
            raise ValueError("transition cost configuration hash must be lowercase SHA-256")


@dataclass(frozen=True, slots=True)
class ConstraintEvaluationInput:
    decision_timestamp: TimestampNs
    input_snapshot_id: str
    target_weights: tuple[AllocationWeight, ...]
    current_weights: tuple[AllocationWeight, ...]
    eligibility: tuple[InstrumentEligibility, ...]
    nav: Money
    available_cash: Money
    liquidity_capacities: tuple[LiquidityCapacity, ...] = ()
    estimated_transition_cost: TransitionCostEstimate | None = None

    def __post_init__(self) -> None:
        if not self.input_snapshot_id.strip():
            raise ValueError("input_snapshot_id must be nonempty")
        for name, values in (
            ("target weights", self.target_weights),
            ("current weights", self.current_weights),
            ("eligibility", self.eligibility),
            ("liquidity capacities", self.liquidity_capacities),
        ):
            ids = tuple(item.instrument_id for item in values)
            if len(ids) != len(set(ids)):
                raise ValueError(f"{name} must have unique instrument identifiers")
        if self.nav.amount <= 0:
            raise ValueError("NAV must be positive")
        if self.available_cash.currency != self.nav.currency:
            raise ValueError("available cash and NAV currencies must match")
        if self.available_cash.amount < 0:
            raise ValueError("available cash must be nonnegative")
        if any(
            item.maximum_trade_notional.currency != self.nav.currency
            for item in self.liquidity_capacities
        ):
            raise ValueError("liquidity capacities and NAV currencies must match")
        if any(
            item.available_at.value > self.decision_timestamp.value
            for item in self.liquidity_capacities
        ):
            raise ValueError(
                "liquidity capacity is not logically available by the decision timestamp"
            )
        if (
            self.estimated_transition_cost is not None
            and self.estimated_transition_cost.amount.currency != self.nav.currency
        ):
            raise ValueError("transition cost and NAV currencies must match")


@dataclass(frozen=True, slots=True)
class ConstraintResult:
    constraint_id: str
    category: ConstraintCategory
    status: ConstraintStatus
    severity: ConstraintSeverity
    measured_value: Decimal | None
    threshold: Decimal | None
    violation_magnitude: Decimal | None
    evaluated_at: TimestampNs
    diagnostic: str


@dataclass(frozen=True, slots=True)
class InfeasibilityIssue:
    code: str
    diagnostic: str
    instrument_ids: tuple[InstrumentId, ...] = ()
    category: ConstraintCategory = ConstraintCategory.MIN_POSITIONS


@dataclass(frozen=True, slots=True)
class InfeasibilityReport:
    evaluated_at: TimestampNs
    issues: tuple[InfeasibilityIssue, ...]

    @property
    def feasible(self) -> bool:
        return not self.issues


@dataclass(frozen=True, slots=True)
class ConstraintEvaluationReport:
    policy_version: str
    configuration: ConstraintConfiguration
    evaluation_input: ConstraintEvaluationInput
    input_snapshot_id: str
    evaluated_at: TimestampNs
    outcome: ConstraintOutcome
    results: tuple[ConstraintResult, ...]
    infeasibility: InfeasibilityReport
    turnover: Decimal
    gross_exposure: Decimal
    net_exposure: Decimal
    allocated_instruments: tuple[InstrumentId, ...]


class PortfolioConstraintEvaluator:
    """Pure evaluator; it never changes the proposal, account or ledger."""

    def __init__(self, configuration: ConstraintConfiguration) -> None:
        self.configuration = configuration

    def preflight(
        self,
        eligibility: tuple[InstrumentEligibility, ...],
        evaluated_at: TimestampNs,
    ) -> InfeasibilityReport:
        eligible_long = {
            item.instrument_id
            for item in eligibility
            if item.valid and item.signal_direction is SignalDirection.LONG
        }
        issues: list[InfeasibilityIssue] = []
        minimum_by_instrument: dict[InstrumentId, Decimal] = {}
        for rule in self.configuration.rules:
            if (
                rule.enabled
                and rule.category is ConstraintCategory.INSTRUMENT_WEIGHT
                and rule.minimum is not None
                and rule.scope[0] in eligible_long
            ):
                instrument_id = rule.scope[0]
                minimum_by_instrument[instrument_id] = max(
                    minimum_by_instrument.get(instrument_id, Decimal(0)), rule.minimum
                )
        maximum_by_instrument: dict[InstrumentId, Decimal] = {}
        for rule in self.configuration.rules:
            if (
                rule.enabled
                and rule.category is ConstraintCategory.INSTRUMENT_WEIGHT
                and rule.maximum is not None
            ):
                instrument_id = rule.scope[0]
                maximum_by_instrument[instrument_id] = min(
                    maximum_by_instrument.get(instrument_id, rule.maximum), rule.maximum
                )
        for instrument_id in sorted(
            set(minimum_by_instrument) & set(maximum_by_instrument), key=str
        ):
            if minimum_by_instrument[instrument_id] > maximum_by_instrument[instrument_id]:
                issues.append(
                    InfeasibilityIssue(
                        "CONFLICTING_INSTRUMENT_BOUNDS",
                        "separate minimum and maximum rules conflict for one instrument",
                        (instrument_id,),
                        ConstraintCategory.INSTRUMENT_WEIGHT,
                    )
                )
        minimum_total = sum(minimum_by_instrument.values(), Decimal(0))
        gross_caps = [
            rule.threshold
            for rule in self.configuration.rules
            if rule.enabled
            and rule.category is ConstraintCategory.GROSS_EXPOSURE
            and rule.threshold is not None
        ]
        if gross_caps and minimum_total > min(gross_caps):
            issues.append(
                InfeasibilityIssue(
                    "MINIMUM_WEIGHTS_EXCEED_GROSS_CAP",
                    "sum of eligible minimum weights exceeds the tightest gross exposure cap",
                    tuple(sorted(eligible_long, key=str)),
                    ConstraintCategory.GROSS_EXPOSURE,
                )
            )
        minimum_positions = [
            rule.threshold
            for rule in self.configuration.rules
            if rule.enabled
            and rule.category is ConstraintCategory.MIN_POSITIONS
            and rule.threshold is not None
        ]
        if (
            eligible_long
            and minimum_positions
            and max(minimum_positions) > Decimal(len(eligible_long))
        ):
            issues.append(
                InfeasibilityIssue(
                    "INSUFFICIENT_ELIGIBLE_INSTRUMENTS",
                    "minimum diversification count exceeds valid LONG instrument count",
                    tuple(sorted(eligible_long, key=str)),
                    ConstraintCategory.MIN_POSITIONS,
                )
            )
        fully_invested = [
            rule.threshold
            for rule in self.configuration.rules
            if rule.enabled
            and rule.category is ConstraintCategory.FULLY_INVESTED
            and rule.threshold is not None
        ]
        if not eligible_long and fully_invested and max(fully_invested) > 0:
            issues.append(
                InfeasibilityIssue(
                    "NO_ELIGIBLE_LONG_FOR_FULLY_INVESTED_POLICY",
                    "fully-invested exposure is required but no valid LONG instrument remains",
                    category=ConstraintCategory.FULLY_INVESTED,
                )
            )
        if len(set(fully_invested)) > 1:
            issues.append(
                InfeasibilityIssue(
                    "CONFLICTING_FULLY_INVESTED_TARGETS",
                    "multiple fully-invested rules specify different target exposures",
                    category=ConstraintCategory.FULLY_INVESTED,
                )
            )
        if fully_invested and minimum_total > min(fully_invested):
            issues.append(
                InfeasibilityIssue(
                    "MINIMUM_WEIGHTS_EXCEED_FULLY_INVESTED_TARGET",
                    "sum of eligible minimum weights exceeds fully-invested target",
                    tuple(sorted(eligible_long, key=str)),
                    ConstraintCategory.FULLY_INVESTED,
                )
            )
        return InfeasibilityReport(evaluated_at, tuple(issues))

    def evaluate(self, inputs: ConstraintEvaluationInput) -> ConstraintEvaluationReport:
        for rule in self.configuration.rules:
            if (
                rule.unit is ConstraintUnit.CURRENCY_AMOUNT
                and rule.currency != inputs.nav.currency
            ):
                raise ValueError(
                    f"constraint {rule.constraint_id!r} currency does not match NAV currency"
                )
        inputs = replace(
            inputs,
            target_weights=tuple(
                sorted(inputs.target_weights, key=lambda item: str(item.instrument_id))
            ),
            current_weights=tuple(
                sorted(inputs.current_weights, key=lambda item: str(item.instrument_id))
            ),
            eligibility=tuple(sorted(inputs.eligibility, key=lambda item: str(item.instrument_id))),
            liquidity_capacities=tuple(
                sorted(inputs.liquidity_capacities, key=lambda item: str(item.instrument_id))
            ),
        )
        target = {item.instrument_id: item.weight for item in inputs.target_weights}
        current = {item.instrument_id: item.weight for item in inputs.current_weights}
        eligibility = {item.instrument_id: item for item in inputs.eligibility}
        capacities = {
            item.instrument_id: item.maximum_trade_notional for item in inputs.liquidity_capacities
        }
        preflight = self.preflight(inputs.eligibility, inputs.decision_timestamp)
        gross = sum((abs(value) for value in target.values()), Decimal(0))
        net = sum(target.values(), Decimal(0))
        turnover_l1 = sum(
            (
                abs(target.get(instrument_id, Decimal(0)) - current.get(instrument_id, Decimal(0)))
                for instrument_id in sorted(set(target) | set(current), key=str)
            ),
            Decimal(0),
        )
        turnover = (
            turnover_l1
            if self.configuration.turnover_convention is TurnoverConvention.GROSS_L1
            else turnover_l1 / Decimal(2)
        )
        allocated = tuple(sorted((key for key, value in target.items() if value != 0), key=str))
        results: list[ConstraintResult] = []
        for instrument_id in sorted(set(target) - set(eligibility), key=str):
            results.append(
                self._result(
                    f"ELIGIBILITY:{instrument_id}",
                    ConstraintCategory.INSTRUMENT_WEIGHT,
                    ConstraintStatus.MISSING_REQUIRED_INFORMATION,
                    ConstraintSeverity.FATAL,
                    abs(target[instrument_id]),
                    None,
                    None,
                    inputs.decision_timestamp,
                    "target instrument has no explicit eligibility state",
                )
            )
        for item in inputs.eligibility:
            weight = target.get(item.instrument_id)
            if weight is None:
                results.append(
                    self._result(
                        f"ELIGIBILITY:{item.instrument_id}",
                        ConstraintCategory.INSTRUMENT_WEIGHT,
                        ConstraintStatus.MISSING_REQUIRED_INFORMATION,
                        ConstraintSeverity.FATAL,
                        None,
                        None,
                        None,
                        inputs.decision_timestamp,
                        (
                            "explicit target weight is missing for an instrument "
                            "with eligibility metadata"
                        ),
                    )
                )
            elif (not item.valid or item.signal_direction is SignalDirection.FLAT) and weight != 0:
                results.append(
                    self._result(
                        f"ELIGIBILITY:{item.instrument_id}",
                        ConstraintCategory.INSTRUMENT_WEIGHT,
                        ConstraintStatus.VIOLATED,
                        ConstraintSeverity.FATAL,
                        abs(weight),
                        Decimal(0),
                        abs(weight),
                        inputs.decision_timestamp,
                        "invalid or valid FLAT instrument must receive exactly zero target weight",
                    )
                )
            else:
                results.append(
                    self._result(
                        f"ELIGIBILITY:{item.instrument_id}",
                        ConstraintCategory.INSTRUMENT_WEIGHT,
                        ConstraintStatus.SATISFIED,
                        ConstraintSeverity.FATAL,
                        abs(weight),
                        Decimal(0),
                        Decimal(0),
                        inputs.decision_timestamp,
                        "Stage 1 instrument eligibility rule satisfied",
                    )
                )
        if preflight.issues:
            for issue in preflight.issues:
                results.append(
                    self._result(
                        f"INFEASIBLE:{issue.code}",
                        issue.category,
                        ConstraintStatus.INFEASIBLE,
                        ConstraintSeverity.FATAL,
                        None,
                        None,
                        None,
                        inputs.decision_timestamp,
                        issue.diagnostic,
                    )
                )
        for rule in sorted(self.configuration.rules, key=lambda item: item.constraint_id):
            if not rule.enabled:
                results.append(
                    self._result(
                        rule.constraint_id,
                        rule.category,
                        ConstraintStatus.NOT_APPLICABLE,
                        rule.severity,
                        None,
                        rule.threshold,
                        None,
                        inputs.decision_timestamp,
                        "constraint is disabled by the immutable policy configuration",
                    )
                )
                continue
            try:
                results.append(
                    self._evaluate_rule(
                        rule, inputs, target, current, capacities, gross, net, turnover
                    )
                )
            except (ArithmeticError, ValueError) as exc:
                results.append(
                    self._result(
                        rule.constraint_id,
                        rule.category,
                        ConstraintStatus.EVALUATION_FAILURE,
                        rule.severity,
                        None,
                        rule.threshold,
                        None,
                        inputs.decision_timestamp,
                        f"constraint evaluation failed: {type(exc).__name__}: {exc}",
                    )
                )
        if preflight.issues:
            outcome = ConstraintOutcome.INFEASIBLE
        elif any(item.status is ConstraintStatus.EVALUATION_FAILURE for item in results):
            outcome = ConstraintOutcome.EVALUATION_FAILURE
        elif any(
            item.status is ConstraintStatus.VIOLATED
            and item.severity in (ConstraintSeverity.HARD, ConstraintSeverity.FATAL)
            for item in results
        ):
            outcome = ConstraintOutcome.VIOLATED
        elif (
            not any(
                item.valid and item.signal_direction is SignalDirection.LONG
                for item in inputs.eligibility
            )
            and not allocated
            and not any(
                item.constraint_id.startswith("ELIGIBILITY:")
                and item.status is ConstraintStatus.MISSING_REQUIRED_INFORMATION
                for item in results
            )
        ):
            outcome = ConstraintOutcome.NO_ALLOCATION
        elif any(item.status is ConstraintStatus.MISSING_REQUIRED_INFORMATION for item in results):
            outcome = ConstraintOutcome.MISSING_REQUIRED_INFORMATION
        else:
            outcome = ConstraintOutcome.SATISFIED
        return ConstraintEvaluationReport(
            self.configuration.policy_version,
            self.configuration,
            inputs,
            inputs.input_snapshot_id,
            inputs.decision_timestamp,
            outcome,
            tuple(sorted(results, key=lambda item: item.constraint_id)),
            preflight,
            turnover,
            gross,
            net,
            allocated,
        )

    def _evaluate_rule(
        self,
        rule: ConstraintRule,
        inputs: ConstraintEvaluationInput,
        target: dict[InstrumentId, Decimal],
        current: dict[InstrumentId, Decimal],
        capacities: dict[InstrumentId, Money],
        gross: Decimal,
        net: Decimal,
        turnover: Decimal,
    ) -> ConstraintResult:
        category = rule.category
        measured: Decimal | None = None
        threshold = rule.threshold
        if category is ConstraintCategory.INSTRUMENT_WEIGHT:
            instrument_id = rule.scope[0]
            if instrument_id not in target:
                return self._missing(
                    rule, inputs, "target weight is missing for constrained instrument"
                )
            eligibility = next(
                (item for item in inputs.eligibility if item.instrument_id == instrument_id),
                None,
            )
            if eligibility is None:
                return self._missing(rule, inputs, "instrument eligibility is missing")
            measured = abs(target[instrument_id])
            if not eligibility.valid or eligibility.signal_direction is SignalDirection.FLAT:
                return self._result(
                    rule.constraint_id,
                    category,
                    ConstraintStatus.NOT_APPLICABLE,
                    rule.severity,
                    measured,
                    rule.maximum,
                    None,
                    inputs.decision_timestamp,
                    (
                        "instrument-specific allocation bounds do not apply to "
                        "invalid or FLAT instruments"
                    ),
                )
            if rule.minimum is not None and measured < rule.minimum:
                return self._violation(
                    rule, inputs, measured, rule.minimum, rule.minimum - measured
                )
            if rule.maximum is not None and measured > rule.maximum:
                return self._violation(
                    rule, inputs, measured, rule.maximum, measured - rule.maximum
                )
            threshold = rule.maximum if rule.maximum is not None else rule.minimum
        elif category is ConstraintCategory.GROSS_EXPOSURE:
            measured = gross
        elif category is ConstraintCategory.NET_EXPOSURE:
            measured = abs(net)
        elif category is ConstraintCategory.GROUP_EXPOSURE:
            missing = tuple(item for item in rule.scope if item not in target)
            if missing:
                return self._missing(
                    rule,
                    inputs,
                    "group exposure requires explicit target weights for all scoped instruments",
                )
            measured = sum((abs(target[item]) for item in rule.scope), Decimal(0))
        elif category is ConstraintCategory.TURNOVER:
            measured = turnover
        elif category is ConstraintCategory.TRANSACTION_COST:
            if inputs.estimated_transition_cost is None:
                return self._missing(
                    rule, inputs, "Stage 6 transaction-cost estimate is unavailable"
                )
            measured = inputs.estimated_transition_cost.amount.amount
        elif category is ConstraintCategory.INSTRUMENT_TRANSACTION_COST:
            if inputs.estimated_transition_cost is None:
                return self._missing(
                    rule, inputs, "Stage 6 transaction-cost estimate is unavailable"
                )
            instrument_id = rule.scope[0]
            instrument_costs = {
                item.instrument_id: item.amount
                for item in inputs.estimated_transition_cost.instrument_costs
            }
            if instrument_id not in instrument_costs:
                return self._missing(
                    rule, inputs, "asset-specific transition-cost estimate is unavailable"
                )
            measured = instrument_costs[instrument_id].amount
        elif category is ConstraintCategory.LIQUIDITY:
            if inputs.nav.currency != inputs.available_cash.currency:
                return self._missing(
                    rule, inputs, "liquidity capacity currency does not match account currency"
                )
            missing = tuple(
                item for item in rule.scope if item not in capacities or item not in target
            )
            if missing:
                return self._missing(
                    rule, inputs, "explicit liquidity capacity or target weight is missing"
                )
            trade_notionals = {
                item: abs(target[item] - current.get(item, Decimal(0))) * inputs.nav.amount
                for item in rule.scope
            }
            for instrument_id, trade_notional in trade_notionals.items():
                effective_limit = min(
                    rule.threshold or Decimal(0), capacities[instrument_id].amount
                )
                if trade_notional > effective_limit:
                    return self._violation(
                        rule,
                        inputs,
                        trade_notional,
                        effective_limit,
                        trade_notional - effective_limit,
                    )
            measured = max(trade_notionals.values(), default=Decimal(0))
        elif category is ConstraintCategory.CASH_FEASIBILITY:
            if inputs.estimated_transition_cost is None:
                return self._missing(
                    rule, inputs, "cash feasibility requires an explicit Stage 6 cost estimate"
                )
            buy_notional = (
                sum(
                    (
                        max(
                            target.get(item, Decimal(0)) - current.get(item, Decimal(0)),
                            Decimal(0),
                        )
                        for item in sorted(set(target) | set(current), key=str)
                    ),
                    Decimal(0),
                )
                * inputs.nav.amount
            )
            sell_notional = (
                sum(
                    (
                        max(
                            current.get(item, Decimal(0)) - target.get(item, Decimal(0)),
                            Decimal(0),
                        )
                        for item in sorted(set(target) | set(current), key=str)
                    ),
                    Decimal(0),
                )
                * inputs.nav.amount
            )
            measured = (
                inputs.available_cash.amount
                + sell_notional
                - inputs.estimated_transition_cost.amount.amount
                - buy_notional
            )
            if threshold is None:
                return self._missing(rule, inputs, "cash feasibility reserve threshold is missing")
            if measured < threshold:
                return self._violation(rule, inputs, measured, threshold, threshold - measured)
        elif category is ConstraintCategory.MIN_POSITIONS:
            if threshold is None:
                return self._missing(rule, inputs, "minimum positions threshold is missing")
            if not any(
                item.valid and item.signal_direction is SignalDirection.LONG
                for item in inputs.eligibility
            ):
                return self._result(
                    rule.constraint_id,
                    category,
                    ConstraintStatus.NOT_APPLICABLE,
                    rule.severity,
                    Decimal(0),
                    threshold,
                    None,
                    inputs.decision_timestamp,
                    "no valid LONG instrument remains; explicit no-allocation outcome applies",
                )
            eligible_allocated = sum(
                1
                for item in inputs.eligibility
                if item.valid
                and item.signal_direction is SignalDirection.LONG
                and target.get(item.instrument_id, Decimal(0)) != 0
            )
            measured = Decimal(eligible_allocated)
            if measured < threshold:
                return self._violation(rule, inputs, measured, threshold, threshold - measured)
        elif category is ConstraintCategory.LONG_ONLY:
            negative = tuple(item for item, value in target.items() if value < 0)
            if negative:
                return self._violation(
                    rule,
                    inputs,
                    sum((abs(target[item]) for item in negative), Decimal(0)),
                    Decimal(0),
                    sum((abs(target[item]) for item in negative), Decimal(0)),
                )
            measured = Decimal(0)
            threshold = Decimal(0)
        elif category is ConstraintCategory.CASH_BALANCE:
            if threshold is None:
                return self._missing(rule, inputs, "minimum cash threshold is missing")
            measured = inputs.available_cash.amount
            if measured < threshold:
                return self._violation(rule, inputs, measured, threshold, threshold - measured)
        elif category is ConstraintCategory.FULLY_INVESTED:
            if threshold is None:
                return self._missing(rule, inputs, "fully-invested target is missing")
            measured = net
            if abs(measured - threshold) > self.configuration.numeric_tolerance:
                return self._violation(rule, inputs, measured, threshold, abs(measured - threshold))
        if threshold is not None and category not in (
            ConstraintCategory.INSTRUMENT_WEIGHT,
            ConstraintCategory.LIQUIDITY,
            ConstraintCategory.CASH_FEASIBILITY,
            ConstraintCategory.FULLY_INVESTED,
        ):
            if measured is not None and measured > threshold:
                return self._violation(rule, inputs, measured, threshold, measured - threshold)
        return self._result(
            rule.constraint_id,
            category,
            ConstraintStatus.SATISFIED,
            rule.severity,
            measured,
            threshold,
            Decimal(0),
            inputs.decision_timestamp,
            "constraint satisfied",
        )

    @staticmethod
    def _result(
        constraint_id: str,
        category: ConstraintCategory,
        status: ConstraintStatus,
        severity: ConstraintSeverity,
        measured: Decimal | None,
        threshold: Decimal | None,
        violation: Decimal | None,
        timestamp: TimestampNs,
        diagnostic: str,
    ) -> ConstraintResult:
        return ConstraintResult(
            constraint_id,
            category,
            status,
            severity,
            measured,
            threshold,
            violation,
            timestamp,
            diagnostic,
        )

    def _missing(
        self, rule: ConstraintRule, inputs: ConstraintEvaluationInput, diagnostic: str
    ) -> ConstraintResult:
        return self._result(
            rule.constraint_id,
            rule.category,
            ConstraintStatus.MISSING_REQUIRED_INFORMATION,
            rule.severity,
            None,
            rule.threshold,
            None,
            inputs.decision_timestamp,
            diagnostic,
        )

    def _violation(
        self,
        rule: ConstraintRule,
        inputs: ConstraintEvaluationInput,
        measured: Decimal,
        threshold: Decimal,
        magnitude: Decimal,
    ) -> ConstraintResult:
        return self._result(
            rule.constraint_id,
            rule.category,
            ConstraintStatus.VIOLATED,
            rule.severity,
            measured,
            threshold,
            magnitude,
            inputs.decision_timestamp,
            "measured value exceeds or fails the configured constraint",
        )


def serialize_constraint_report(report: ConstraintEvaluationReport) -> bytes:
    """Serialize an immutable evaluation report using the Stage 2 canonical format."""
    return canonical_json_bytes(report)
