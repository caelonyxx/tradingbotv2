from dataclasses import replace
from typing import cast

import pytest

from momentum_research_lab.verification.certification import (
    CertificationFinding,
    ReleaseManifest,
    ReleaseStatus,
    certify_release,
)
from momentum_research_lab.verification.evidence import (
    EvidenceCategory,
    EvidenceRecord,
    EvidenceResult,
    EvidenceSeverity,
    create_evidence_record,
)
from momentum_research_lab.verification.registry import (
    EvidenceRegistry,
    EvidenceSnapshot,
)

COMMIT = "a" * 40
OTHER_COMMIT = "c" * 40
SNAPSHOT = "dataset:sha256:" + "b" * 64
LOCK_HASH = "d" * 64
CONFIG_HASH = "e" * 64


def _record(
    *,
    category: EvidenceCategory = EvidenceCategory.MATHEMATICAL,
    result: EvidenceResult = EvidenceResult.PASS,
    severity: EvidenceSeverity = EvidenceSeverity.LOW,
    executed_at_ns: int = 100,
    test_id: str = "audit-1",
    diagnostic: str = "Independent reference comparison passed.",
    severity_justification: str | None = None,
) -> EvidenceRecord:
    rationale = severity_justification or (
        f"{severity.value} severity reflects the documented impact of this audit result."
    )
    return create_evidence_record(
        chunk="8.1",
        subsystem="stage-5.features",
        category=category,
        test_or_audit_id=test_id,
        executed_at_ns=executed_at_ns,
        repository_commit=COMMIT,
        input_snapshot_id=SNAPSHOT,
        result=result,
        severity=severity,
        severity_justification=rationale,
        diagnostic=diagnostic,
        artifact_location="docs/evidence/report.md",
    )


def _release(
    snapshot: EvidenceSnapshot,
    **overrides: object,
) -> ReleaseManifest:
    arguments: dict[str, object] = {
        "repository_commit": COMMIT,
        "evaluated_at_ns": 1_000,
        "max_evidence_age_ns": 10_000,
        "release_candidate_id": "stage-8-rc-1",
        "python_compatibility_matrix": ("3.11", "3.12", "3.13"),
        "dependency_lock_sha256": LOCK_HASH,
        "configuration_fingerprints": (CONFIG_HASH,),
        "dataset_identifiers": ("dataset:historical-fixture-v1",),
        "test_results": (("full-suite", "PASS"),),
        "coverage_results": (("stage-8.6", 97.0),),
        "static_analysis_results": (("mypy", "PASS"), ("ruff", "PASS")),
        "required_categories": (EvidenceCategory.MATHEMATICAL,),
    }
    arguments.update(overrides)
    return certify_release(snapshot, **cast(dict[str, object], arguments))


def test_evidence_identity_excludes_execution_timestamp_but_retains_it() -> None:
    first = _record(executed_at_ns=100)
    second = _record(executed_at_ns=200)
    assert first.evidence_id == second.evidence_id
    assert first.executed_at_ns == 100
    assert second.executed_at_ns == 200
    assert first.severity_justification


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("chunk", "9.1", "8.1 through 8.6"),
        ("category", "mathematical", "EvidenceCategory"),
        ("result", "PASS", "EvidenceResult"),
        ("severity", "LOW", "EvidenceSeverity"),
        ("subsystem", "", "must be nonempty"),
        ("test_or_audit_id", "", "must be nonempty"),
        ("input_snapshot_id", "", "must be nonempty"),
        ("severity_justification", "", "must be nonempty"),
        ("diagnostic", "", "must be nonempty"),
        ("artifact_location", "", "must be nonempty"),
        ("executed_at_ns", True, "must be an integer"),
        ("executed_at_ns", -1, "nonnegative"),
        ("repository_commit", "short", "full lowercase Git SHA"),
        ("evidence_id", "bad", "lowercase SHA-256"),
        ("diagnostic", "changed", "does not match canonical"),
    ],
)
def test_evidence_record_rejects_invalid_or_tampered_fields(
    field: str, value: object, message: str
) -> None:
    record = _record()
    with pytest.raises(ValueError, match=message):
        replace(record, **{field: value})


def test_registry_is_append_only_idempotent_and_canonically_ordered() -> None:
    registry = EvidenceRegistry()
    temporal = _record(category=EvidenceCategory.TEMPORAL, test_id="temporal")
    mathematical = _record(test_id="math")
    updated = registry.append(temporal).append(mathematical)
    assert registry.records == ()
    assert updated.records == tuple(
        sorted(
            updated.records,
            key=lambda item: (
                item.chunk,
                item.subsystem,
                item.category.value,
                item.test_or_audit_id,
                item.evidence_id,
            ),
        )
    )
    assert updated.append(_record(test_id="math", executed_at_ns=999)) == updated
    snapshot = updated.snapshot()
    assert snapshot.records == updated.records
    assert len(snapshot.snapshot_sha256) == 64
    assert snapshot.to_bytes()


def test_registry_and_snapshot_reject_duplicate_noncanonical_or_tampered_state() -> None:
    first = _record(test_id="a")
    second = _record(category=EvidenceCategory.TEMPORAL, test_id="b")
    registry = EvidenceRegistry().append_many((first, second))
    snapshot = registry.snapshot()
    with pytest.raises(ValueError, match="duplicate identities"):
        EvidenceRegistry((first, first))
    with pytest.raises(ValueError, match="canonical order"):
        EvidenceRegistry(tuple(reversed(registry.records)))
    with pytest.raises(ValueError, match="duplicate identities"):
        replace(snapshot, records=(first, first))
    with pytest.raises(ValueError, match="canonical order"):
        replace(snapshot, records=tuple(reversed(snapshot.records)))
    with pytest.raises(ValueError, match="digest"):
        replace(snapshot, snapshot_sha256="f" * 64)


def test_certification_blocks_high_severity_gap_and_missing_categories() -> None:
    registry = EvidenceRegistry().append_many(
        (
            _record(),
            _record(
                result=EvidenceResult.INDETERMINATE,
                severity=EvidenceSeverity.HIGH,
                test_id="stage4.performance-gap",
                diagnostic="Stage 4 backtest and performance analytics are absent.",
            ),
        )
    )
    decision = _release(
        registry.snapshot(),
        required_categories=(EvidenceCategory.MATHEMATICAL, EvidenceCategory.ACCOUNTING),
    )
    assert decision.status is ReleaseStatus.BLOCKED
    assert any(item.code == "UNRESOLVED_INDETERMINATE" for item in decision.findings)
    assert any(item.code == "MISSING_REQUIRED_CATEGORY" for item in decision.findings)
    assert "BLOCKED" in decision.to_markdown()
    assert decision.to_bytes()


def test_certification_requires_fresh_passing_evidence() -> None:
    registry = EvidenceRegistry().append(
        _record(executed_at_ns=10, category=EvidenceCategory.TEMPORAL)
    )
    decision = _release(
        registry.snapshot(),
        evaluated_at_ns=100,
        max_evidence_age_ns=20,
        required_categories=(EvidenceCategory.TEMPORAL,),
    )
    assert decision.status is ReleaseStatus.BLOCKED
    assert any(item.code == "STALE_REQUIRED_EVIDENCE" for item in decision.findings)
    assert any(item.code == "MISSING_REQUIRED_CATEGORY" for item in decision.findings)


def test_certification_rejects_future_and_wrong_commit_evidence() -> None:
    future = EvidenceRegistry().append(
        _record(executed_at_ns=2_000, category=EvidenceCategory.TEMPORAL)
    )
    future_decision = _release(
        future.snapshot(),
        evaluated_at_ns=1_000,
        required_categories=(EvidenceCategory.TEMPORAL,),
    )
    assert future_decision.status is ReleaseStatus.BLOCKED
    assert any(item.code == "EVIDENCE_FROM_FUTURE" for item in future_decision.findings)

    mismatch = _release(
        EvidenceRegistry().append(_record()).snapshot(),
        repository_commit=OTHER_COMMIT,
    )
    assert mismatch.status is ReleaseStatus.BLOCKED
    assert any(item.code == "COMMIT_MISMATCH" for item in mismatch.findings)


def test_outstanding_defects_block_even_a_scoped_certification() -> None:
    registry = EvidenceRegistry().append(_record())
    decision = _release(
        registry.snapshot(),
        outstanding_defects=("Stage 4 backtest and performance analytics are absent.",),
    )
    assert decision.status is ReleaseStatus.BLOCKED
    assert any(
        item.code == "UNRESOLVED_OUTSTANDING_DEFECTS"
        and item.severity is EvidenceSeverity.HIGH
        for item in decision.findings
    )


def test_certification_is_deterministic_and_emits_complete_report() -> None:
    registry = EvidenceRegistry().append(_record())
    first = _release(registry.snapshot())
    second = _release(registry.snapshot())
    assert first.to_bytes() == second.to_bytes()
    assert first.manifest_sha256 == second.manifest_sha256
    assert first.status is ReleaseStatus.CERTIFIED
    report = first.to_markdown()
    assert report.startswith("# Stage 8 Final Technical Report")
    assert report.count("## ") == 16
    assert "Supporting evidence references" in report


def test_medium_severity_is_conditional_and_low_severity_is_nonblocking() -> None:
    medium_registry = EvidenceRegistry().append_many(
        (
            _record(test_id="math-pass"),
            _record(
                result=EvidenceResult.INDETERMINATE,
                severity=EvidenceSeverity.MEDIUM,
                test_id="multi-timeframe-gap",
                diagnostic="Multi-timeframe data is not implemented.",
            ),
        )
    )
    conditional = _release(medium_registry.snapshot())
    assert conditional.status is ReleaseStatus.CONDITIONAL
    assert any(
        item.code == "UNRESOLVED_INDETERMINATE" and item.severity is EvidenceSeverity.MEDIUM
        for item in conditional.findings
    )

    low_registry = EvidenceRegistry().append(
        _record(
            result=EvidenceResult.INDETERMINATE,
            severity=EvidenceSeverity.LOW,
            diagnostic="Optional note is not applicable.",
        )
    )
    non_blocking = _release(low_registry.snapshot(), required_categories=())
    assert non_blocking.status is ReleaseStatus.CERTIFIED


def test_critical_failure_rejects_release_and_empty_registry_is_not_evaluated() -> None:
    critical = EvidenceRegistry().append(
        _record(
            result=EvidenceResult.FAIL,
            severity=EvidenceSeverity.CRITICAL,
            diagnostic="Critical invariant failed.",
        )
    )
    rejected = _release(critical.snapshot(), required_categories=())
    assert rejected.status is ReleaseStatus.REJECTED
    empty = _release(EvidenceRegistry().snapshot())
    assert empty.status is ReleaseStatus.NOT_EVALUATED
    assert any(item.code == "NO_EVIDENCE" for item in empty.findings)


def test_default_policy_requires_complete_category_and_manifest_metadata() -> None:
    registry = EvidenceRegistry().append(_record())
    incomplete = certify_release(
        registry.snapshot(),
        repository_commit=COMMIT,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
    )
    assert incomplete.status is ReleaseStatus.IN_PROGRESS
    assert any(item.code == "MISSING_REQUIRED_CATEGORY" for item in incomplete.findings)
    assert any(item.code == "INCOMPLETE_RELEASE_MANIFEST" for item in incomplete.findings)
    assert len(incomplete.required_categories) == len(EvidenceCategory)


def test_certification_rejects_invalid_policy_inputs_and_unknown_report_sections() -> None:
    snapshot = EvidenceRegistry().append(_record()).snapshot()
    with pytest.raises(ValueError, match="repository commit"):
        certify_release(
            snapshot,
            repository_commit="bad",
            evaluated_at_ns=100,
            max_evidence_age_ns=1,
        )
    with pytest.raises(ValueError, match="timestamp"):
        _release(snapshot, evaluated_at_ns=True)
    with pytest.raises(ValueError, match="maximum evidence age"):
        _release(snapshot, max_evidence_age_ns=True)
    with pytest.raises(ValueError, match="EvidenceCategory"):
        _release(snapshot, required_categories=("mathematical",))
    with pytest.raises(ValueError, match="unknown section"):
        _release(snapshot, report_sections=(("Unknown", "not allowed"),))


def test_release_manifest_rejects_invalid_schema_metadata_and_digest() -> None:
    manifest = _release(EvidenceRegistry().append(_record()).snapshot())
    invalid_cases = [
        ("schema_version", 2, "schema"),
        ("project_identifier", "", "project and stage"),
        ("stage_identifier", "", "project and stage"),
        ("release_candidate_id", "", "release candidate"),
        ("repository_commit", "short", "repository commit"),
        ("dependency_lock_sha256", "bad", "dependency lock"),
        ("evidence_snapshot_sha256", "bad", "evidence snapshot"),
        ("python_compatibility_matrix", (), "compatibility matrix"),
        ("configuration_fingerprints", (), "configuration fingerprints"),
        ("configuration_fingerprints", ("bad",), "configuration fingerprints"),
        ("dataset_identifiers", (), "dataset identifiers"),
        ("python_compatibility_matrix", ("3.12", "3.11"), "unique and sorted"),
        ("configuration_fingerprints", (CONFIG_HASH, CONFIG_HASH), "unique and sorted"),
        ("dataset_identifiers", ("z", "a"), "unique and sorted"),
        ("evidence_ids", ("z", "a"), "unique and sorted"),
        ("test_results", (("z", "PASS"), ("a", "PASS")), "canonically sorted"),
        ("coverage_results", (("x", float("nan")),), "finite values"),
        ("coverage_results", (("x", 101.0),), "finite values"),
        ("static_analysis_results", (("z", "PASS"), ("a", "PASS")), "canonically sorted"),
        ("report_sections", (), "15 required sections"),
        ("report_sections", tuple((name, "") for name, _ in manifest.report_sections), "nonempty"),
        ("manifest_sha256", "f" * 64, "digest"),
    ]
    for field, value, message in invalid_cases:
        with pytest.raises(ValueError, match=message):
            replace(manifest, **{field: value})


def test_certification_finding_requires_explicit_content() -> None:
    with pytest.raises(ValueError, match="must be nonempty"):
        CertificationFinding("", EvidenceSeverity.HIGH, "missing")
    with pytest.raises(ValueError, match="must be nonempty"):
        CertificationFinding("MISSING", EvidenceSeverity.HIGH, "")
