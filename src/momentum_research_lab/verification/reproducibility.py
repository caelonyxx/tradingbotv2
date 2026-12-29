"""Immutable reproducibility manifests and artifact verification for Stage 8.5."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from momentum_research_lab.engine.replay.replay_engine import ReplayMode, ReplayReport
from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.metadata import SoftwareMetadata
from momentum_research_lab.infrastructure.run_context import RunContext
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")


@dataclass(frozen=True, slots=True)
class ArtifactDigest:
    """Content identity for one safe repository-relative run artifact."""

    name: str
    sha256: str
    byte_size: int

    def __post_init__(self) -> None:
        path = PurePosixPath(self.name)
        if (
            not self.name
            or not path.parts
            or path.is_absolute()
            or chr(92) in self.name
            or chr(0) in self.name
            or str(path) != self.name
            or any(part in {"", ".", ".."} for part in path.parts)
        ):
            raise ValueError("artifact name must be a normalized safe relative path")
        if not _SHA256.fullmatch(self.sha256):
            raise ValueError("artifact digest must be lowercase SHA-256")
        if (
            isinstance(self.byte_size, bool)
            or not isinstance(self.byte_size, int)
            or self.byte_size < 0
        ):
            raise ValueError("artifact byte size must be a nonnegative integer")

    @classmethod
    def from_bytes(cls, name: str, content: bytes) -> ArtifactDigest:
        if not isinstance(content, bytes):
            raise TypeError("artifact content must be bytes")
        return cls(name, sha256_bytes(content), len(content))


@dataclass(frozen=True, slots=True)
class ReproducibilityManifest:
    """Run provenance plus stable content identity for deterministic reproduction."""

    schema_version: int
    run_id: str
    experiment_id: str | None
    created_at_ns: int
    environment: str
    application_version: str
    python_version: str
    python_implementation: str
    operating_system: str
    platform_release: str
    architecture: str
    package_versions: tuple[tuple[str, str | None], ...]
    code_revision: str
    configuration_sha256: str
    research_configuration_sha256: str
    dependency_lock_sha256: str
    dataset_revision_ids: tuple[str, ...]
    random_seed: int | None
    event_ordering_policy: str
    scheduler_version: str
    numerical_library_versions: tuple[tuple[str, str], ...]
    operator_versions: tuple[tuple[str, str], ...]
    processed_event_ids: tuple[str, ...]
    input_event_digests: tuple[tuple[str, str], ...]
    processed_event_count: int
    duplicate_event_count: int
    failed_event_count: int
    journal_identity: str
    replay_manifest_sha256: str
    final_state_sha256: str
    artifacts: tuple[ArtifactDigest, ...]

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version != 1:
            raise ValueError("unsupported reproducibility manifest schema")
        if not self.run_id.strip() or not self.environment.strip():
            raise ValueError("run identity and environment must be nonempty")
        if (
            isinstance(self.created_at_ns, bool)
            or not isinstance(self.created_at_ns, int)
            or self.created_at_ns < 0
        ):
            raise ValueError("manifest creation timestamp must be nonnegative")
        text_fields = (
            self.application_version,
            self.python_version,
            self.python_implementation,
            self.operating_system,
            self.platform_release,
            self.architecture,
            self.event_ordering_policy,
            self.scheduler_version,
        )
        if any(not value.strip() for value in text_fields):
            raise ValueError("software and scheduler identity fields must be nonempty")
        if not _GIT_SHA.fullmatch(self.code_revision):
            raise ValueError("code revision must be a full lowercase 40-character Git SHA")
        for digest in (
            self.configuration_sha256,
            self.research_configuration_sha256,
            self.dependency_lock_sha256,
            self.journal_identity,
            self.replay_manifest_sha256,
            self.final_state_sha256,
        ):
            if not _SHA256.fullmatch(digest):
                raise ValueError("reproducibility identities must be lowercase SHA-256")
        if self.random_seed is not None and (
            isinstance(self.random_seed, bool)
            or not isinstance(self.random_seed, int)
            or self.random_seed < 0
            or self.random_seed > 2**32 - 1
        ):
            raise ValueError("random seed must be an unsigned 32-bit integer or None")
        for count in (
            self.processed_event_count,
            self.duplicate_event_count,
            self.failed_event_count,
        ):
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise ValueError("replay event counts must be nonnegative integers")
        if self.processed_event_count != len(self.processed_event_ids):
            raise ValueError("processed event count does not match ordered event identities")
        if len(self.processed_event_ids) != len(set(self.processed_event_ids)):
            raise ValueError("processed event identities must be unique")
        if any(not item for item in self.processed_event_ids):
            raise ValueError("processed event identities must be nonempty")
        if tuple(event_id for event_id, _ in self.input_event_digests) != self.processed_event_ids:
            raise ValueError("input event digests must match the processed event order")
        if any(not _SHA256.fullmatch(digest) for _, digest in self.input_event_digests):
            raise ValueError("input event identities must be lowercase SHA-256")
        if self.failed_event_count != 0:
            raise ValueError("reproducibility manifest cannot certify failed replay events")
        if (
            any(not item for item in self.dataset_revision_ids)
            or tuple(sorted(set(self.dataset_revision_ids))) != self.dataset_revision_ids
        ):
            raise ValueError("dataset revision identities must be nonempty, unique and sorted")
        for entries, allow_missing in (
            (self.package_versions, True),
            (self.numerical_library_versions, False),
            (self.operator_versions, False),
        ):
            names = tuple(name for name, _ in entries)
            if names != tuple(sorted(set(names))) or any(not name.strip() for name in names):
                raise ValueError("software and operator version names must be unique and sorted")
            if any(not value for _, value in entries if not allow_missing):
                raise ValueError("required numerical and operator versions must be nonempty")
            if any(value is not None and not value.strip() for _, value in entries):
                raise ValueError("package versions must be nonempty when supplied")
        artifact_names = tuple(item.name for item in self.artifacts)
        if not artifact_names or artifact_names != tuple(sorted(set(artifact_names))):
            raise ValueError("run artifacts must be nonempty, unique and sorted")

    def _payload(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "experiment_id": self.experiment_id,
            "created_at_ns": self.created_at_ns,
            "environment": self.environment,
            "application_version": self.application_version,
            "python_version": self.python_version,
            "python_implementation": self.python_implementation,
            "operating_system": self.operating_system,
            "platform_release": self.platform_release,
            "architecture": self.architecture,
            "package_versions": self.package_versions,
            "code_revision": self.code_revision,
            "configuration_sha256": self.configuration_sha256,
            "research_configuration_sha256": self.research_configuration_sha256,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "dataset_revision_ids": self.dataset_revision_ids,
            "random_seed": self.random_seed,
            "event_ordering_policy": self.event_ordering_policy,
            "scheduler_version": self.scheduler_version,
            "numerical_library_versions": self.numerical_library_versions,
            "operator_versions": self.operator_versions,
            "processed_event_ids": self.processed_event_ids,
            "input_event_digests": self.input_event_digests,
            "processed_event_count": self.processed_event_count,
            "duplicate_event_count": self.duplicate_event_count,
            "failed_event_count": self.failed_event_count,
            "journal_identity": self.journal_identity,
            "replay_manifest_sha256": self.replay_manifest_sha256,
            "final_state_sha256": self.final_state_sha256,
            "artifacts": tuple(
                {"name": item.name, "sha256": item.sha256, "byte_size": item.byte_size}
                for item in self.artifacts
            ),
        }

    def to_bytes(self) -> bytes:
        """Return canonical manifest bytes, including run-specific audit fields."""
        return canonical_json_bytes(self._payload())

    @property
    def manifest_sha256(self) -> str:
        return sha256_bytes(self.to_bytes())

    @property
    def reproduction_fingerprint(self) -> str:
        """Hash stable inputs and outputs, excluding run ID and wall-clock creation time."""
        payload = self._payload()
        for key in (
            "run_id",
            "experiment_id",
            "created_at_ns",
            "journal_identity",
            "replay_manifest_sha256",
        ):
            payload.pop(key)
        return sha256_bytes(canonical_json_bytes(payload))

    def verify_artifact(self, name: str, content: bytes) -> None:
        """Raise when an artifact is absent or differs from its recorded bytes."""
        if not isinstance(content, bytes):
            raise TypeError("artifact content must be bytes")
        match = next((item for item in self.artifacts if item.name == name), None)
        if match is None:
            raise ValueError("artifact is not present in the reproducibility manifest")
        if len(content) != match.byte_size or sha256_bytes(content) != match.sha256:
            raise ValueError("artifact content does not match the reproducibility manifest")


def build_reproducibility_manifest(
    run_context: RunContext,
    software: SoftwareMetadata,
    replay: ReplayReport,
    *,
    research_configuration_sha256: str,
    dependency_lock_bytes: bytes,
    input_event_digests: tuple[tuple[str, str], ...],
    artifacts: tuple[tuple[str, bytes], ...],
) -> ReproducibilityManifest:
    """Bind explicit run, environment, replay, lockfile and artifact evidence."""
    if replay.mode is not ReplayMode.VERIFICATION or not replay.complete:
        raise ValueError("reproducibility requires a complete verification replay")
    if (
        replay.parity_passed is not True
        or replay.expected_state_sha256 != replay.final_state_sha256
    ):
        raise ValueError("reproducibility requires successful final-state replay parity")
    if replay.failed_event_count != 0:
        raise ValueError("reproducibility cannot be built from failed replay events")
    replay_manifest = replay.manifest
    if str(run_context.run_id) != str(replay_manifest.replay_id):
        raise ValueError("run context and replay manifest identities differ")
    if run_context.configuration_hash != replay_manifest.config_sha256:
        raise ValueError("run context and replay configuration hashes differ")
    if run_context.code_revision != replay_manifest.code_revision:
        raise ValueError("run context and replay code revisions differ")
    if run_context.random_seed != replay_manifest.random_seed:
        raise ValueError("run context and replay random seeds differ")
    if run_context.software_version != replay_manifest.software_version:
        raise ValueError("run context and replay software versions differ")
    if software.application_version != run_context.software_version:
        raise ValueError("software metadata application version differs from run context")
    if (
        software.source_revision is not None
        and software.source_revision != run_context.code_revision
    ):
        raise ValueError("software metadata source revision differs from run context")
    if not _GIT_SHA.fullmatch(run_context.code_revision or ""):
        raise ValueError("reproducibility requires a full source commit identity")
    if not isinstance(dependency_lock_bytes, bytes) or not dependency_lock_bytes:
        raise ValueError("a nonempty locked dependency file is required")
    if not artifacts:
        raise ValueError("at least one run artifact is required")
    if tuple(event_id for event_id, _ in input_event_digests) != replay.processed_event_ids:
        raise ValueError("input event digests must match the replay's processed event order")

    package_versions = tuple(sorted(software.package_versions))
    package_map = dict(package_versions)
    numerical_versions = tuple(sorted(replay_manifest.numerical_library_versions))
    if not {"numpy", "scipy"}.issubset({name for name, _ in numerical_versions}):
        raise ValueError("reproducibility requires explicit NumPy and SciPy versions")
    if not replay_manifest.operator_versions:
        raise ValueError("reproducibility requires explicit operator versions")
    if not replay_manifest.dataset_revision_ids:
        raise ValueError("reproducibility requires dataset revision identities")
    for name, expected_version in numerical_versions:
        if package_map.get(name) != expected_version:
            raise ValueError(f"software metadata does not match replay numerical library {name}")
    artifact_digests = tuple(
        sorted(
            (ArtifactDigest.from_bytes(name, content) for name, content in artifacts),
            key=lambda item: item.name,
        )
    )
    return ReproducibilityManifest(
        schema_version=1,
        run_id=str(run_context.run_id),
        experiment_id=(
            None if run_context.experiment_id is None else str(run_context.experiment_id)
        ),
        created_at_ns=run_context.created_at_ns.value,
        environment=run_context.environment.value,
        application_version=software.application_version,
        python_version=software.python_version,
        python_implementation=software.python_implementation,
        operating_system=software.operating_system,
        platform_release=software.platform_release,
        architecture=software.architecture,
        package_versions=package_versions,
        code_revision=run_context.code_revision or "",
        configuration_sha256=run_context.configuration_hash,
        research_configuration_sha256=research_configuration_sha256,
        dependency_lock_sha256=sha256_bytes(dependency_lock_bytes),
        dataset_revision_ids=tuple(sorted(replay_manifest.dataset_revision_ids)),
        random_seed=run_context.random_seed,
        event_ordering_policy=replay_manifest.event_ordering_policy,
        scheduler_version=replay_manifest.scheduler_version,
        numerical_library_versions=numerical_versions,
        operator_versions=tuple(sorted(replay_manifest.operator_versions)),
        processed_event_ids=replay.processed_event_ids,
        input_event_digests=input_event_digests,
        processed_event_count=replay.processed_event_count,
        duplicate_event_count=replay.duplicate_event_count,
        failed_event_count=replay.failed_event_count,
        journal_identity=replay_manifest.journal_identity,
        replay_manifest_sha256=sha256_bytes(replay_manifest.to_bytes()),
        final_state_sha256=replay.final_state_sha256,
        artifacts=artifact_digests,
    )
