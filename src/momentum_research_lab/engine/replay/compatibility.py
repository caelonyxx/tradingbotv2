"""Explicit checkpoint compatibility policy; incompatible state is never restored silently."""

from __future__ import annotations

import re
from dataclasses import dataclass

from momentum_research_lab.engine.errors import CheckpointCompatibilityError
from momentum_research_lab.engine.replay.checkpoint import CheckpointManifest


@dataclass(frozen=True, slots=True)
class ReplayCompatibility:
    config_sha256: str
    dataset_revision_ids: tuple[str, ...]
    supported_component_schema_versions: tuple[tuple[str, int], ...]
    code_revision: str | None = None
    require_exact_code_revision: bool = False

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", self.config_sha256):
            raise ValueError("compatibility configuration hash must be lowercase SHA-256")
        if any(not item for item in self.dataset_revision_ids):
            raise ValueError("expected dataset revision IDs must be nonempty")
        if len(self.dataset_revision_ids) != len(set(self.dataset_revision_ids)):
            raise ValueError("expected dataset revision IDs must be unique")
        if len(self.supported_component_schema_versions) != len(
            {name for name, _ in self.supported_component_schema_versions}
        ):
            raise ValueError("supported component schema names must be unique")
        if any(
            not name or isinstance(version, bool) or not isinstance(version, int) or version < 1
            for name, version in self.supported_component_schema_versions
        ):
            raise ValueError("supported component schemas must have positive integer versions")
        if self.require_exact_code_revision and not self.code_revision:
            raise ValueError("exact code compatibility requires an expected code revision")


def validate_checkpoint_compatibility(
    manifest: CheckpointManifest, expected: ReplayCompatibility
) -> None:
    if manifest.config_sha256 != expected.config_sha256:
        raise CheckpointCompatibilityError("checkpoint configuration hash is incompatible")
    if manifest.dataset_revision_ids != expected.dataset_revision_ids:
        raise CheckpointCompatibilityError("checkpoint dataset revisions are incompatible")
    supported = dict(expected.supported_component_schema_versions)
    recorded = dict(manifest.component_schema_versions)
    if recorded != supported:
        raise CheckpointCompatibilityError(
            "checkpoint component schema set is missing, extra, or unsupported",
            context={"recorded": recorded, "supported": supported},
        )
    if expected.require_exact_code_revision and manifest.code_revision != expected.code_revision:
        raise CheckpointCompatibilityError("checkpoint code revision is incompatible")
