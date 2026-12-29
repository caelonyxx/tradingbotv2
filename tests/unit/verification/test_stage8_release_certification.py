from dataclasses import replace

import pytest

from momentum_research_lab.verification.certification import (
    ReleaseStatus,
    certify_release,
)
from momentum_research_lab.verification.evidence import (
    EvidenceCategory,
    EvidenceResult,
    EvidenceSeverity,
    create_evidence_record,
)
from momentum_research_lab.verification.registry import EvidenceRegistry

COMMIT = "a" * 40
SNAPSHOT = "dataset:sha256:" + "b" * 64


def _record(
    *,
    category: EvidenceCategory = EvidenceCategory.MATHEMATICAL,
    result: EvidenceResult = EvidenceResult.PASS,
    severity: EvidenceSeverity = EvidenceSeverity.LOW,
    executed_at_ns: int = 100,
    test_id: str = "audit-1",
    diagnostic: str = "Independent reference comparison passed.",
    severity_justification: str = "Severity is low because no material impact was observed.",
):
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
        severity_justification=severity_justification,
        diagnostic=diagnostic,
        artifact_location="docs/evidence/report.md",
    )


def test_evidence_identity_excludes_execution_timestamp_but_retains_it() -> None:
    first = _record(executed_at_ns=100)
    second = _record(executed_at_ns=200)
    assert first.evidence_id == second.evidence_id
    assert first.executed_at_ns == 100
    assert second.executed_at_ns == 200


def test_evidence_record_rejects_tampered_identity_and_invalid_fields() -> None:
    record = _record()
    with pytest.raises(ValueError, match="does not match canonical"):
        replace(record, diagnostic="changed")
    with pytest.raises(ValueError, match="full lowercase Git SHA"):
        create_evidence_record(
            chunk="8.1",
            subsystem="stage-5",
            category=EvidenceCategory.MATHEMATICAL,
            test_or_audit_id="x",
            executed_at_ns=1,
            repository_commit="short",
            input_snapshot_id=SNAPSHOT,
            result=EvidenceResult.PASS,
            severity=EvidenceSeverity.LOW,
            severity_justification="No material impact was observed.",
            diagnostic="ok",
            artifact_location="report.md",
        )
    with pytest.raises(ValueError, match="8.1 through 8.6"):
        create_evidence_record(
            chunk="9.1",
            subsystem="stage-5",
            category=EvidenceCategory.MATHEMATICAL,
            test_or_audit_id="x",
            executed_at_ns=1,
            repository_commit=COMMIT,
            input_snapshot_id=SNAPSHOT,
            result=EvidenceResult.PASS,
            severity=EvidenceSeverity.LOW,
            severity_justification="No material impact was observed.",
            diagnostic="ok",
            artifact_location="report.md",
        )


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


def test_registry_rejects_duplicate_snapshot_ids() -> None:
    record = _record()
    with pytest.raises(ValueError, match="duplicate identities"):
        EvidenceRegistry((record, record))


def test_certification_blocks_missing_categories_and_high_severity_gap() -> None:
    registry = EvidenceRegistry().append_many(
        (
            _record(),
            _record(
                category=EvidenceCategory.MATHEMATICAL,
                result=EvidenceResult.INDETERMINATE,
                severity=EvidenceSeverity.HIGH,
                test_id="stage4.performance-gap",
                diagnostic="Stage 4 backtest and performance analytics are absent.",
            ),
        )
    )
    decision = certify_release(
        registry.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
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
    decision = certify_release(
        registry.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=100,
        max_evidence_age_ns=20,
        required_categories=(EvidenceCategory.TEMPORAL,),
    )
    assert decision.status is ReleaseStatus.BLOCKED
    assert any(item.code == "STALE_REQUIRED_EVIDENCE" for item in decision.findings)
    assert any(item.code == "MISSING_REQUIRED_CATEGORY" for item in decision.findings)


def test_certification_rejects_future_evidence_and_invalid_policy_inputs() -> None:
    registry = EvidenceRegistry().append(
        _record(executed_at_ns=200, category=EvidenceCategory.TEMPORAL)
    )
    decision = certify_release(
        registry.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=100,
        max_evidence_age_ns=1_000,
        required_categories=(EvidenceCategory.TEMPORAL,),
    )
    assert decision.status is ReleaseStatus.BLOCKED
    assert any(item.code == "EVIDENCE_FROM_FUTURE" for item in decision.findings)
    with pytest.raises(ValueError, match="repository commit"):
        certify_release(
            registry.snapshot(),
            repository_commit="bad",
            evaluated_at_ns=100,
            max_evidence_age_ns=1,
        )


def test_certification_is_deterministic_for_same_snapshot_and_policy() -> None:
    registry = EvidenceRegistry().append(_record())
    first = certify_release(
        registry.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
        required_categories=(EvidenceCategory.MATHEMATICAL,),
    )
    second = certify_release(
        registry.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
        required_categories=(EvidenceCategory.MATHEMATICAL,),
    )
    assert first.to_bytes() == second.to_bytes()
    assert first.manifest_sha256 == second.manifest_sha256
    assert first.status is ReleaseStatus.CERTIFIED


def test_medium_severity_is_blocking_and_low_severity_is_nonblocking() -> None:
    medium = EvidenceRegistry().append(
        _record(
            result=EvidenceResult.INDETERMINATE,
            severity=EvidenceSeverity.MEDIUM,
            diagnostic="Multi-timeframe data is not implemented.",
        )
    )
    blocked = certify_release(
        medium.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
        required_categories=(EvidenceCategory.MATHEMATICAL,),
    )
    assert blocked.status is ReleaseStatus.BLOCKED

    low = EvidenceRegistry().append(
        _record(
            result=EvidenceResult.INDETERMINATE,
            severity=EvidenceSeverity.LOW,
            diagnostic="Optional note is not applicable.",
        )
    )
    non_blocking = certify_release(
        low.snapshot(),
        repository_commit="c" * 40,
        evaluated_at_ns=1_000,
        max_evidence_age_ns=10_000,
        required_categories=(),
    )
    assert non_blocking.status is ReleaseStatus.CERTIFIED
