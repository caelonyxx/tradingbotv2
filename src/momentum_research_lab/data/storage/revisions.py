"""Content-aware dataset revision identity and comparison."""

from __future__ import annotations

import re
from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import DatasetRevisionId
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class RevisionInputs:
    source_hashes: tuple[str, ...]
    parser_version: str
    validator_version: str
    adapter_version: str
    normalization_config_hash: str
    storage_schema_version: int

    def __post_init__(self) -> None:
        if not self.source_hashes or any(
            not re.fullmatch(r"[0-9a-f]{64}", item) for item in self.source_hashes
        ):
            raise ValueError("revision identity requires lowercase SHA-256 source hashes")
        if any(
            not value.strip()
            for value in (
                self.parser_version,
                self.validator_version,
                self.adapter_version,
                self.normalization_config_hash,
            )
        ):
            raise ValueError("revision identity versions and config hash must be nonempty")
        if not re.fullmatch(r"[0-9a-f]{64}", self.normalization_config_hash):
            raise ValueError("normalization_config_hash must be lowercase SHA-256")
        if self.storage_schema_version < 1:
            raise ValueError("storage schema version must be positive")


def create_revision_id(inputs: RevisionInputs) -> DatasetRevisionId:
    """Return a stable revision ID covering every transformation input."""
    digest = sha256_bytes(canonical_json_bytes(inputs))
    return DatasetRevisionId(f"rev-{digest}")


@dataclass(frozen=True, slots=True)
class RevisionComparison:
    added_keys: tuple[tuple[str, str, str, int], ...]
    removed_keys: tuple[tuple[str, str, str, int], ...]
    changed_keys: tuple[tuple[str, str, str, int], ...]


def compare_bar_revisions(
    previous: tuple[DailyBar, ...] | list[DailyBar],
    current: tuple[DailyBar, ...] | list[DailyBar],
) -> RevisionComparison:
    """Compare normalized bars by their natural identity without mutating either revision."""
    def index(
        records: tuple[DailyBar, ...] | list[DailyBar],
    ) -> dict[tuple[str, str, str, int], DailyBar]:
        result: dict[tuple[str, str, str, int], DailyBar] = {}
        for bar in records:
            key = (
                str(bar.venue_id),
                str(bar.instrument_id),
                bar.interval.value,
                bar.bar_start_ns.value,
            )
            if key in result:
                raise ValueError("revision comparison requires unique natural bar keys")
            result[key] = bar
        return result

    before = index(previous)
    after = index(current)
    before_keys = set(before)
    after_keys = set(after)
    added = tuple(sorted(after_keys - before_keys))
    removed = tuple(sorted(before_keys - after_keys))
    changed = tuple(
        sorted(
            key
            for key in before_keys.intersection(after_keys)
            if before[key] != after[key]
        )
    )
    return RevisionComparison(added_keys=added, removed_keys=removed, changed_keys=changed)
