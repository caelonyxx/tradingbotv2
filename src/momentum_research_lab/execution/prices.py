"""Timestamped decision and execution price references with revision provenance."""

from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import DatasetRevisionId
from momentum_research_lab.domain.primitives import Price, TimestampNs


@dataclass(frozen=True, slots=True)
class DecisionPrice:
    price: Price
    timestamp_ns: TimestampNs
    dataset_revision_id: DatasetRevisionId
    source_event_id: str

    def __post_init__(self) -> None:
        if not self.source_event_id.strip():
            raise ValueError("decision price requires source event identity")


@dataclass(frozen=True, slots=True)
class ExecutionPrice:
    price: Price
    timestamp_ns: TimestampNs
    dataset_revision_id: DatasetRevisionId
    market_data_event_id: str

    def __post_init__(self) -> None:
        if not self.market_data_event_id.strip():
            raise ValueError("execution price requires market-data event identity")
