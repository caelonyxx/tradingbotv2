"""Immutable experiment manifest and reproducibility identity."""

from dataclasses import dataclass

from momentum_research_lab.domain.enums import ExecutionModel
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    ExperimentId,
    InstrumentId,
    RunId,
    StrategyId,
)
from momentum_research_lab.domain.primitives import TimestampNs


@dataclass(frozen=True, slots=True)
class ExperimentManifest:
    experiment_id: ExperimentId
    run_id: RunId
    strategy_id: StrategyId
    strategy_version: str
    dataset_id: DatasetId
    dataset_revision_id: DatasetRevisionId
    instrument_universe: tuple[InstrumentId, ...]
    start_timestamp_ns: TimestampNs
    end_timestamp_ns: TimestampNs
    execution_model: ExecutionModel
    configuration_hash: str
    code_revision: str
    created_at_ns: TimestampNs
    manifest_schema_version: int = 1
    random_seed: int | None = None
    configuration_parameters: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if self.end_timestamp_ns.value <= self.start_timestamp_ns.value:
            raise ValueError("experiment end must be after start")
        if len(self.instrument_universe) != len(set(self.instrument_universe)):
            raise ValueError("experiment universe contains duplicate instruments")
        if len(self.configuration_hash) != 64 or any(
            c not in "0123456789abcdef" for c in self.configuration_hash
        ):
            raise ValueError("configuration_hash must be a lowercase SHA-256 digest")
        if not self.strategy_version.strip() or not self.code_revision.strip():
            raise ValueError("strategy version and code revision must be nonempty")
        if self.manifest_schema_version <= 0:
            raise ValueError("manifest schema version must be positive")
        if self.random_seed is not None and self.random_seed < 0:
            raise ValueError("random seed must be nonnegative")
        keys = tuple(key for key, _ in self.configuration_parameters)
        if len(keys) != len(set(keys)):
            raise ValueError("configuration parameter keys must be unique")
        for key, value in self.configuration_parameters:
            if not key.strip() or not value.strip():
                raise ValueError("configuration parameter keys and values must be nonempty")
