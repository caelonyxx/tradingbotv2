"""Content-addressed in-memory feature result cache."""

from dataclasses import dataclass
from hashlib import sha256

from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class FeatureCacheKey:
    feature_id: FeatureId
    feature_version: str
    parameter_hash: str
    configuration_hash: str
    instrument_id: str
    observation_ts_ns: int
    dataset_id: str
    dataset_revision_id: str
    lineage_digest: str
    numerical_policy_version: str
    implementation_version: str

    def __post_init__(self) -> None:
        for name in (
            "feature_version",
            "configuration_hash",
            "instrument_id",
            "dataset_id",
            "dataset_revision_id",
            "numerical_policy_version",
            "implementation_version",
        ):
            if not getattr(self, name).strip():
                raise ValueError(f"{name} must be nonempty")
        if self.observation_ts_ns < 0:
            raise ValueError("observation timestamp must be nonnegative")
        for name in ("parameter_hash", "configuration_hash", "lineage_digest"):
            value = getattr(self, name)
            if len(value) != 64 or any(char not in "0123456789abcdef" for char in value):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")

    @property
    def digest(self) -> str:
        return sha256(canonical_json_bytes(self)).hexdigest()


class FeatureCache:
    def __init__(self) -> None:
        self._items: dict[str, FeatureResult] = {}

    def get(self, key: FeatureCacheKey) -> FeatureResult | None:
        return self._items.get(key.digest)

    def put(self, key: FeatureCacheKey, result: FeatureResult) -> None:
        if result.feature_id != key.feature_id or result.feature_version != key.feature_version:
            raise ValueError("cache result feature identity does not match its key")
        if result.parameter_hash != key.parameter_hash:
            raise ValueError("cache result parameter hash does not match its key")
        if result.configuration_hash != key.configuration_hash:
            raise ValueError("cache result configuration hash does not match its key")
        if result.numerical_policy_version != key.numerical_policy_version:
            raise ValueError("cache result numerical policy does not match its key")
        if str(result.instrument_id) != key.instrument_id:
            raise ValueError("cache result instrument does not match its key")
        if result.observation_ts_ns.value != key.observation_ts_ns:
            raise ValueError("cache result timestamp does not match its key")
        if str(result.dataset_id) != key.dataset_id:
            raise ValueError("cache result dataset does not match its key")
        if str(result.dataset_revision_id) != key.dataset_revision_id:
            raise ValueError("cache result revision does not match its key")
        if result.lineage_digest != key.lineage_digest:
            raise ValueError("cache result lineage does not match its key")
        if result.implementation_version != key.implementation_version:
            raise ValueError("cache result implementation does not match its key")
        self._items[key.digest] = result

    def invalidate_revision(self, dataset_revision_id: str) -> int:
        keys = [
            key
            for key, value in self._items.items()
            if str(value.dataset_revision_id) == dataset_revision_id
        ]
        for key in keys:
            del self._items[key]
        return len(keys)

    def __len__(self) -> int:
        return len(self._items)
