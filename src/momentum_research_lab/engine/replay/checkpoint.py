"""Versioned checkpoint metadata and immutable snapshot bundle contracts."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from momentum_research_lab.domain.identifiers import EventId, ExperimentId, RunId
from momentum_research_lab.engine.replay.state_snapshot import StateSnapshot
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_CHECKPOINT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@dataclass(frozen=True, slots=True)
class CheckpointManifest:
    schema_version: int
    checkpoint_id: str
    run_id: RunId
    experiment_id: ExperimentId | None
    simulation_time_ns: int | None
    last_committed_journal_sequence: int
    last_committed_event_id: EventId | None
    snapshot_path: str
    snapshot_sha256: str
    snapshot_byte_size: int
    config_sha256: str
    dataset_revision_ids: tuple[str, ...]
    code_revision: str
    component_schema_versions: tuple[tuple[str, int], ...]
    creation_metadata: tuple[tuple[str, str], ...] = ()

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported checkpoint manifest schema version")
        if not _CHECKPOINT_ID.fullmatch(self.checkpoint_id):
            raise ValueError("invalid checkpoint ID")
        if self.simulation_time_ns is not None and (
            isinstance(self.simulation_time_ns, bool)
            or not isinstance(self.simulation_time_ns, int)
            or self.simulation_time_ns < 0
        ):
            raise ValueError("checkpoint simulation time must be nonnegative")
        if (
            isinstance(self.last_committed_journal_sequence, bool)
            or not isinstance(self.last_committed_journal_sequence, int)
            or self.last_committed_journal_sequence < 0
        ):
            raise ValueError("last committed journal sequence must be nonnegative")
        if (
            isinstance(self.snapshot_byte_size, bool)
            or not isinstance(self.snapshot_byte_size, int)
            or self.snapshot_byte_size < 1
        ):
            raise ValueError("snapshot byte size must be positive")
        if not _SHA256.fullmatch(self.snapshot_sha256) or not _SHA256.fullmatch(
            self.config_sha256
        ):
            raise ValueError("checkpoint hashes must be lowercase SHA-256")
        if (
            not self.snapshot_path
            or self.snapshot_path.startswith("/")
            or ".." in self.snapshot_path
        ):
            raise ValueError("snapshot path must be a safe relative path")
        if not self.code_revision.strip():
            raise ValueError("checkpoint code revision must be nonempty")
        if any(not isinstance(item, str) or not item for item in self.dataset_revision_ids):
            raise ValueError("checkpoint dataset revision references must be nonempty")
        if len(self.dataset_revision_ids) != len(set(self.dataset_revision_ids)):
            raise ValueError("checkpoint dataset revision references must be unique")
        names = [name for name, _ in self.component_schema_versions]
        if len(names) != len(set(names)) or any(not name.strip() for name in names):
            raise ValueError("checkpoint component schema names must be unique and nonempty")
        if any(
            isinstance(version, bool) or not isinstance(version, int) or version < 1
            for _, version in self.component_schema_versions
        ):
            raise ValueError("checkpoint component schema versions must be positive")
        metadata_keys = [key for key, _ in self.creation_metadata]
        if any(not key for key in metadata_keys) or len(metadata_keys) != len(set(metadata_keys)):
            raise ValueError("checkpoint creation metadata keys must be unique and nonempty")

    def to_bytes(self) -> bytes:
        return canonical_json_bytes(self)

    @classmethod
    def from_bytes(cls, content: bytes) -> CheckpointManifest:
        try:
            value = json.loads(content)
            return cls(
                schema_version=value["schema_version"],
                checkpoint_id=value["checkpoint_id"],
                run_id=RunId(value["run_id"]),
                experiment_id=(
                    None if value["experiment_id"] is None else ExperimentId(value["experiment_id"])
                ),
                simulation_time_ns=value["simulation_time_ns"],
                last_committed_journal_sequence=value["last_committed_journal_sequence"],
                last_committed_event_id=(
                    None
                    if value["last_committed_event_id"] is None
                    else EventId(value["last_committed_event_id"])
                ),
                snapshot_path=value["snapshot_path"],
                snapshot_sha256=value["snapshot_sha256"],
                snapshot_byte_size=value["snapshot_byte_size"],
                config_sha256=value["config_sha256"],
                dataset_revision_ids=tuple(value["dataset_revision_ids"]),
                code_revision=value["code_revision"],
                component_schema_versions=tuple(
                    (str(item[0]), item[1]) for item in value["component_schema_versions"]
                ),
                creation_metadata=tuple(
                    (str(item[0]), str(item[1])) for item in value["creation_metadata"]
                ),
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("invalid checkpoint manifest") from exc


@dataclass(frozen=True, slots=True)
class CheckpointBundle:
    manifest: CheckpointManifest
    snapshot: StateSnapshot
    manifest_sha256: str
