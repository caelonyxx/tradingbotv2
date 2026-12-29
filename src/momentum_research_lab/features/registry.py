"""Explicit feature registry with immutable parameterized registrations."""

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.features.base import Feature
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureCategory, FeatureMetadata
from momentum_research_lab.features.parameters import FeatureParameterSchema
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class FeatureRegistrySnapshot:
    schema_version: int
    registrations: tuple[tuple[str, str, str, str, str, str], ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported feature registry snapshot schema")
        if self.registrations != tuple(sorted(self.registrations)):
            raise ValueError("feature registry snapshot must be canonically ordered")

    @property
    def digest(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()


@dataclass(frozen=True, slots=True)
class FeatureRegistration:
    feature: Feature
    metadata: FeatureMetadata
    parameter_schema: FeatureParameterSchema
    parameters: tuple[tuple[str, object], ...]
    parameter_hash: str

    @property
    def feature_id(self) -> FeatureId:
        return self.metadata.feature_id

    @property
    def feature_version(self) -> str:
        return self.metadata.feature_version


class FeatureRegistry:
    def __init__(self) -> None:
        self._registrations: dict[tuple[FeatureId, str], FeatureRegistration] = {}

    def register(
        self,
        feature: Feature,
        parameter_schema: FeatureParameterSchema,
        parameters: dict[str, object] | None = None,
    ) -> FeatureRegistration:
        metadata = feature.metadata
        if not isinstance(metadata, FeatureMetadata):
            raise TypeError("feature metadata must be a FeatureMetadata")
        if not feature.implementation_version.strip() or not feature.reference_id.strip():
            raise ValueError(
                "feature implementation and independent reference identifiers are required"
            )
        key = (metadata.feature_id, metadata.feature_version)
        if key in self._registrations:
            raise ValueError(
                f"feature already registered: {metadata.feature_id}@{metadata.feature_version}"
            )
        validated = parameter_schema.validate(parameters)
        registration = FeatureRegistration(
            feature=feature,
            metadata=metadata,
            parameter_schema=parameter_schema,
            parameters=tuple(sorted(validated.items())),
            parameter_hash=parameter_schema.parameter_hash(validated),
        )
        self._registrations[key] = registration
        return registration

    def get(self, feature_id: FeatureId, feature_version: str) -> FeatureRegistration:
        try:
            return self._registrations[(feature_id, feature_version)]
        except KeyError as exc:
            raise LookupError(f"feature not registered: {feature_id}@{feature_version}") from exc

    def versions(self, feature_id: FeatureId) -> tuple[str, ...]:
        return tuple(
            sorted(version for item_id, version in self._registrations if item_id == feature_id)
        )

    def by_category(self, category: FeatureCategory) -> tuple[FeatureRegistration, ...]:
        return tuple(
            sorted(
                (
                    item
                    for item in self._registrations.values()
                    if item.metadata.category is category
                ),
                key=lambda item: (str(item.feature_id), item.feature_version),
            )
        )

    def all(self) -> tuple[FeatureRegistration, ...]:
        return tuple(
            sorted(
                self._registrations.values(),
                key=lambda item: (str(item.feature_id), item.feature_version),
            )
        )

    def snapshot(self) -> FeatureRegistrySnapshot:
        """Return the canonical registry definition snapshot."""
        return FeatureRegistrySnapshot(
            1,
            tuple(
                sorted(
                    (
                        str(item.feature_id),
                        item.feature_version,
                        item.parameter_hash,
                        item.feature.implementation_version,
                        item.feature.reference_id,
                        sha256(canonical_json_bytes(item.metadata)).hexdigest(),
                    )
                    for item in self._registrations.values()
                )
            ),
        )
