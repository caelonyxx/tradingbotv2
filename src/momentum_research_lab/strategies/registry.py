"""Explicit strategy registry with typed parameters and feature compatibility checks."""

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.strategies.base import Strategy
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.metadata import StrategyMetadata
from momentum_research_lab.strategies.parameters import StrategyParameterSchema
from momentum_research_lab.strategies.results import StrategyDecision
from momentum_research_lab.strategies.validation import StrategyCompatibilityError


@dataclass(frozen=True, slots=True)
class StrategyRegistrySnapshot:
    schema_version: int
    registrations: tuple[tuple[str, str, str, str, str, str], ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported strategy registry snapshot schema")
        if self.registrations != tuple(sorted(self.registrations)):
            raise ValueError("strategy registry snapshot must be canonically ordered")

    @property
    def digest(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()


@dataclass(frozen=True, slots=True)
class StrategyRegistration:
    strategy: Strategy
    metadata: StrategyMetadata
    parameter_schema: StrategyParameterSchema
    parameters: tuple[tuple[str, object], ...]
    parameter_hash: str


class StrategyRegistry:
    """Explicit registry; importing a strategy module never registers it implicitly."""

    def __init__(self, feature_registry: FeatureRegistry) -> None:
        self.feature_registry = feature_registry
        self._registrations: dict[tuple[str, str], StrategyRegistration] = {}

    def register(
        self,
        strategy: Strategy,
        parameter_schema: StrategyParameterSchema,
        parameters: dict[str, object] | None = None,
    ) -> StrategyRegistration:
        metadata = strategy.metadata
        if not isinstance(metadata, StrategyMetadata):
            raise TypeError("strategy metadata must be a StrategyMetadata")
        if not strategy.implementation_version.strip() or not strategy.reference_id.strip():
            raise ValueError("strategy implementation and independent reference IDs are required")
        key = (str(metadata.strategy_id), metadata.strategy_version)
        if key in self._registrations:
            raise ValueError(f"strategy already registered: {key[0]}@{key[1]}")
        for dependency in metadata.required_features:
            self.feature_registry.get(dependency.feature_id, dependency.feature_version)
        validated = parameter_schema.validate(parameters or {})
        parameter_hash = parameter_schema.parameter_hash(validated)
        registration = StrategyRegistration(
            strategy=strategy,
            metadata=metadata,
            parameter_schema=parameter_schema,
            parameters=tuple(sorted(validated.items())),
            parameter_hash=parameter_hash,
        )
        self._registrations[key] = registration
        return registration

    def get(self, strategy_id: str, strategy_version: str) -> StrategyRegistration:
        try:
            return self._registrations[(strategy_id, strategy_version)]
        except KeyError as exc:
            raise LookupError(f"strategy not registered: {strategy_id}@{strategy_version}") from exc

    def snapshot(self) -> StrategyRegistrySnapshot:
        rows = tuple(
            sorted(
                (
                    str(item.metadata.strategy_id),
                    item.metadata.strategy_version,
                    item.strategy.implementation_version,
                    item.strategy.reference_id,
                    item.parameter_hash,
                    sha256(canonical_json_bytes(item.metadata)).hexdigest(),
                )
                for item in self._registrations.values()
            )
        )
        return StrategyRegistrySnapshot(schema_version=1, registrations=rows)

    def evaluate(self, context: StrategyContext) -> StrategyDecision:
        registration = self.get(str(context.strategy_id), context.strategy_version)
        metadata = registration.metadata
        if context.instrument_type not in metadata.compatible_instrument_types:
            raise StrategyCompatibilityError("instrument type is incompatible with strategy")
        if context.interval not in metadata.allowed_intervals:
            raise StrategyCompatibilityError("market interval is incompatible with strategy")
        if context.quote_currency.code not in metadata.allowed_quote_currencies:
            raise StrategyCompatibilityError("quote currency is incompatible with strategy")
        for dependency in metadata.required_features:
            if context.feature_result(dependency.feature_id, dependency.feature_version) is None:
                raise StrategyCompatibilityError(
                    f"strategy context missing required feature "
                    f"{dependency.feature_id}@{dependency.feature_version}"
                )
        decision = registration.strategy.evaluate(
            context, registration.parameters, registration.parameter_hash
        )
        required_result_ids: set[str] = set()
        for dependency in metadata.required_features:
            result = context.feature_result(
                dependency.feature_id, dependency.feature_version
            )
            if result is not None:
                required_result_ids.add(result.feature_result_id)
        if (
            decision.parameter_hash != registration.parameter_hash
            or decision.feature_result_id not in required_result_ids
            or decision.strategy_id != metadata.strategy_id
            or decision.strategy_version != metadata.strategy_version
            or decision.instrument_id != context.instrument_id
            or decision.venue_id != context.venue_id
            or decision.decision_ts_ns != context.decision_ts_ns
            or decision.eligible_execution_ts_ns != context.eligible_execution_ts_ns
            or decision.dataset_id != context.dataset_id
            or decision.dataset_revision_id != context.dataset_revision_id
            or decision.instrument_metadata_revision != context.instrument_metadata_revision
            or decision.universe_revision != context.universe_revision
            or decision.configuration_hash != context.configuration_hash
            or decision.causation_event_id != context.causation_event_id
        ):
            raise StrategyCompatibilityError(
                "strategy decision identity does not match its context"
            )
        return decision
