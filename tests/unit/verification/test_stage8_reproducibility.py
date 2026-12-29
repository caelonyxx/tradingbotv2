import hashlib

import pytest

from momentum_research_lab.domain.enums import Environment
from momentum_research_lab.domain.identifiers import ExperimentId, RunId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.engine.replay.replay_engine import (
    ReplayManifest,
    ReplayMode,
    ReplayReport,
)
from momentum_research_lab.engine.scheduler.ordering import EventOrderingKey
from momentum_research_lab.infrastructure.clock import FixedClock
from momentum_research_lab.infrastructure.metadata import SoftwareMetadata
from momentum_research_lab.infrastructure.run_context import create_run_context
from momentum_research_lab.verification.reproducibility import (
    ArtifactDigest,
    ReproducibilityManifest,
    build_reproducibility_manifest,
)

CONFIG_HASH = "a" * 64
RESEARCH_HASH = "b" * 64
CODE_REVISION = "c" * 40
FINAL_STATE_HASH = "d" * 64
JOURNAL_HASH = "e" * 64


def _build(
    *,
    run_id: str = "run-1",
    created_at_ns: int = 100,
    config_hash: str = CONFIG_HASH,
    research_hash: str = RESEARCH_HASH,
    lock_bytes: bytes = b"locked dependencies",
    artifact_content: bytes = b'{"result":"stable"}',
    event_ids: tuple[str, ...] = ("event-1", "event-2"),
    input_event_digests: tuple[tuple[str, str], ...] | None = None,
    journal_hash: str = JOURNAL_HASH,
    code_revision: str = CODE_REVISION,
    source_revision: str | None = CODE_REVISION,
    mode: ReplayMode = ReplayMode.VERIFICATION,
    complete: bool = True,
    parity_passed: bool | None = True,
    failed_event_count: int = 0,
    numerical_versions: tuple[tuple[str, str], ...] = (
        ("scipy", "1.18.1"),
        ("numpy", "2.3.2"),
    ),
    package_versions: tuple[tuple[str, str | None], ...] = (
        ("scipy", "1.18.1"),
        ("pytest", "8.4.0"),
        ("numpy", "2.3.2"),
    ),
    artifacts: tuple[tuple[str, bytes], ...] | None = None,
) -> ReproducibilityManifest:
    run_id_value = RunId(run_id)
    run_context = create_run_context(
        configuration_hash=config_hash,
        software_version="0.1.0",
        environment=Environment.TESTING,
        experiment_id=ExperimentId("experiment-1"),
        code_revision=code_revision,
        random_seed=7,
        clock=FixedClock(TimestampNs(created_at_ns)),
        run_id=run_id_value,
    )
    software = SoftwareMetadata(
        application_version="0.1.0",
        python_version="3.13.1",
        python_implementation="CPython",
        operating_system="Linux",
        platform_release="6.8.0",
        architecture="x86_64",
        package_versions=package_versions,
        source_revision=source_revision,
    )
    replay_manifest = ReplayManifest(
        schema_version=1,
        replay_id=run_id_value,
        dataset_revision_ids=("dataset-b", "dataset-a"),
        journal_identity=journal_hash,
        event_ordering_policy="barrier/source-priority/sequence/source/ingest/derived",
        config_sha256=config_hash,
        software_version="0.1.0",
        code_revision=code_revision,
        numerical_library_versions=numerical_versions,
        random_seed=7,
        scheduler_version="stage-4.2",
        operator_versions=(("rolling_variance", "1.0.0"), ("rolling_mean", "1.0.0")),
    )
    replay = ReplayReport(
        replay_id=run_id_value,
        mode=mode,
        manifest=replay_manifest,
        processed_event_count=len(event_ids),
        duplicate_event_count=0,
        failed_event_count=failed_event_count,
        processed_event_ids=event_ids,
        final_state_sha256=FINAL_STATE_HASH,
        journal_last_sequence=9,
        complete=complete,
        expected_state_sha256=FINAL_STATE_HASH,
        parity_passed=parity_passed,
    )
    selected_artifacts = (
        (
            ("state/final.json", b'{"state":"stable"}'),
            ("reports/summary.json", artifact_content),
        )
        if artifacts is None
        else artifacts
    )
    selected_event_digests = (
        tuple(
            (event_id, hashlib.sha256(event_id.encode("utf-8")).hexdigest())
            for event_id in event_ids
        )
        if input_event_digests is None
        else input_event_digests
    )
    return build_reproducibility_manifest(
        run_context,
        software,
        replay,
        research_configuration_sha256=research_hash,
        dependency_lock_bytes=lock_bytes,
        input_event_digests=selected_event_digests,
        artifacts=selected_artifacts,
    )


def test_manifest_is_canonical_and_sorts_unordered_provenance() -> None:
    first = _build()
    second = _build(
        artifacts=(
            ("reports/summary.json", b'{"result":"stable"}'),
            ("state/final.json", b'{"state":"stable"}'),
        )
    )
    assert first.to_bytes() == second.to_bytes()
    assert first.manifest_sha256 == second.manifest_sha256
    assert first.dataset_revision_ids == ("dataset-a", "dataset-b")
    assert tuple(name for name, _ in first.package_versions) == (
        "numpy",
        "pytest",
        "scipy",
    )
    assert tuple(item.name for item in first.artifacts) == (
        "reports/summary.json",
        "state/final.json",
    )


def test_reproduction_fingerprint_ignores_run_identity_but_tracks_run_content() -> None:
    first = _build()
    second = _build(
        run_id="run-2",
        created_at_ns=999,
        journal_hash="f" * 64,
    )
    assert first.manifest_sha256 != second.manifest_sha256
    assert first.reproduction_fingerprint == second.reproduction_fingerprint

    changed_artifact = _build(artifact_content=b'{"result":"changed"}')
    changed_lock = _build(lock_bytes=b"different lockfile")
    changed_events = _build(event_ids=("event-2", "event-1"))
    changed_event_content = _build(
        input_event_digests=(("event-1", "f" * 64), ("event-2", "0" * 64))
    )
    changed_config = _build(config_hash="9" * 64, research_hash="8" * 64)
    assert first.reproduction_fingerprint != changed_artifact.reproduction_fingerprint
    assert first.reproduction_fingerprint != changed_lock.reproduction_fingerprint
    assert first.reproduction_fingerprint != changed_events.reproduction_fingerprint
    assert first.reproduction_fingerprint != changed_event_content.reproduction_fingerprint
    assert first.reproduction_fingerprint != changed_config.reproduction_fingerprint


def test_artifact_verification_detects_missing_or_modified_content() -> None:
    manifest = _build()
    manifest.verify_artifact("reports/summary.json", b'{"result":"stable"}')
    with pytest.raises(ValueError, match="does not match"):
        manifest.verify_artifact("reports/summary.json", b"tampered")
    with pytest.raises(ValueError, match="not present"):
        manifest.verify_artifact("missing.json", b"content")


def test_reproducibility_requires_complete_verified_replay_and_matching_provenance() -> None:
    with pytest.raises(ValueError, match="complete verification replay"):
        _build(mode=ReplayMode.FULL)
    with pytest.raises(ValueError, match="complete verification replay"):
        _build(complete=False)
    with pytest.raises(ValueError, match="successful final-state replay parity"):
        _build(parity_passed=False)
    with pytest.raises(ValueError, match="failed replay events"):
        _build(failed_event_count=1)
    with pytest.raises(ValueError, match="source revision"):
        _build(source_revision="f" * 40)
    with pytest.raises(ValueError, match="processed event order"):
        _build(input_event_digests=(("event-2", "f" * 64), ("event-1", "0" * 64)))


def test_reproducibility_rejects_missing_lockfile_or_artifacts() -> None:
    with pytest.raises(ValueError, match="locked dependency file"):
        _build(lock_bytes=b"")
    with pytest.raises(ValueError, match="at least one run artifact"):
        _build(artifacts=())


def test_reproducibility_requires_explicit_numerical_and_operator_versions() -> None:
    with pytest.raises(ValueError, match="NumPy and SciPy"):
        _build(numerical_versions=())
    with pytest.raises(ValueError, match="does not match replay numerical library"):
        _build(
            package_versions=(
                ("numpy", "2.3.0"),
                ("pytest", "8.4.0"),
                ("scipy", "1.18.1"),
            )
        )


def test_artifact_paths_and_digests_are_validated() -> None:
    with pytest.raises(ValueError, match="safe relative path"):
        ArtifactDigest.from_bytes("../escape.json", b"x")
    with pytest.raises(ValueError, match="safe relative path"):
        ArtifactDigest.from_bytes(".", b"x")
    with pytest.raises(ValueError, match="safe relative path"):
        ArtifactDigest.from_bytes(r"reports\\summary.json", b"x")
    with pytest.raises(ValueError, match="lowercase SHA-256"):
        ArtifactDigest("result.json", "A" * 64, 1)


def test_event_ordering_keys_are_insertion_order_independent() -> None:
    keys = (
        EventOrderingKey(10, 1, 1, 0, "source-b", 1, 0, 2, -1),
        EventOrderingKey(10, 1, 0, 7, "source-a", 1, 0, 3, -1),
        EventOrderingKey(10, 1, 0, 7, "source-a", 0, 1, 4, -1),
        EventOrderingKey(9, 2, 0, 1, "source-c", 1, 0, 1, -1),
    )
    assert sorted(keys) == sorted(reversed(keys))
    assert sorted(keys)[0].barrier_ts_ns == 9
    same_barrier = sorted(key for key in keys if key.barrier_ts_ns == 10)
    assert same_barrier[0].source_sequence_missing == 0
