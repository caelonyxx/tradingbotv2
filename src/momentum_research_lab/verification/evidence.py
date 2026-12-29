"""Immutable evidence records and canonical evidence identity for Stage 8.6."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")
_CHUNKS = frozenset({"8.1", "8.2", "8.3", "8.4", "8.5", "8.6"})


class EvidenceCategory(StrEnum):
    """Evidence dimensions required by the Stage 8 release contract."""

    ARCHITECTURE = "architecture"
    MATHEMATICAL = "mathematical"
    TEMPORAL = "temporal"
    ACCOUNTING = "accounting"
    ROBUSTNESS = "robustness"
    REPRODUCIBILITY = "reproducibility"
    REGRESSION = "regression"
    STATIC_ANALYSIS = "static-analysis"
    PERFORMANCE = "performance"
    DOCUMENTATION = "documentation"
    AUDITABILITY = "auditability"
    OPERATIONAL = "operational"


class EvidenceResult(StrEnum):
    """Outcome of one precisely identified verification activity."""

    PASS = "PASS"
    FAIL = "FAIL"
    INDETERMINATE = "INDETERMINATE"
    NOT_RUN = "NOT_RUN"


class EvidenceSeverity(StrEnum):
    """Impact classification independent of the evidence result."""

    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


def _identity_payload(
    *,
    chunk: str,
    subsystem: str,
    category: EvidenceCategory,
    test_or_audit_id: str,
    repository_commit: str,
    input_snapshot_id: str,
    result: EvidenceResult,
    severity: EvidenceSeverity,
    severity_justification: str,
    diagnostic: str,
    artifact_location: str,
) -> dict[str, str]:
    return {
        "chunk": chunk,
        "subsystem": subsystem,
        "category": category.value,
        "test_or_audit_id": test_or_audit_id,
        "repository_commit": repository_commit,
        "input_snapshot_id": input_snapshot_id,
        "result": result.value,
        "severity": severity.value,
        "severity_justification": severity_justification,
        "diagnostic": diagnostic,
        "artifact_location": artifact_location,
    }


@dataclass(frozen=True, slots=True)
class EvidenceRecord:
    """Immutable, self-identifying evidence for one test or audit."""

    evidence_id: str
    chunk: str
    subsystem: str
    category: EvidenceCategory
    test_or_audit_id: str
    executed_at_ns: int
    repository_commit: str
    input_snapshot_id: str
    result: EvidenceResult
    severity: EvidenceSeverity
    severity_justification: str
    diagnostic: str
    artifact_location: str

    def __post_init__(self) -> None:
        if self.chunk not in _CHUNKS:
            raise ValueError("evidence chunk must be one of 8.1 through 8.6")
        if not isinstance(self.category, EvidenceCategory):
            raise ValueError("evidence category must be a supported EvidenceCategory")
        if not isinstance(self.result, EvidenceResult):
            raise ValueError("evidence result must be a supported EvidenceResult")
        if not isinstance(self.severity, EvidenceSeverity):
            raise ValueError("evidence severity must be a supported EvidenceSeverity")
        if any(
            not value.strip()
            for value in (
                self.subsystem,
                self.test_or_audit_id,
                self.input_snapshot_id,
                self.severity_justification,
                self.diagnostic,
                self.artifact_location,
            )
        ):
            raise ValueError(
                "evidence identity, snapshot, severity justification, diagnostic and "
                "artifact must be nonempty"
            )
        if isinstance(self.executed_at_ns, bool) or not isinstance(self.executed_at_ns, int):
            raise ValueError("evidence execution timestamp must be an integer")
        if self.executed_at_ns < 0:
            raise ValueError("evidence execution timestamp must be nonnegative")
        if not _GIT_SHA.fullmatch(self.repository_commit):
            raise ValueError("evidence repository commit must be a full lowercase Git SHA")
        if not _SHA256.fullmatch(self.evidence_id):
            raise ValueError("evidence identity must be lowercase SHA-256")
        expected = sha256_bytes(canonical_json_bytes(self.identity_payload()))
        if self.evidence_id != expected:
            raise ValueError("evidence identity does not match canonical evidence content")

    def identity_payload(self) -> dict[str, str]:
        """Return canonical identity fields, excluding execution-time metadata."""
        return _identity_payload(
            chunk=self.chunk,
            subsystem=self.subsystem,
            category=self.category,
            test_or_audit_id=self.test_or_audit_id,
            repository_commit=self.repository_commit,
            input_snapshot_id=self.input_snapshot_id,
            result=self.result,
            severity=self.severity,
            severity_justification=self.severity_justification,
            diagnostic=self.diagnostic,
            artifact_location=self.artifact_location,
        )

    def to_payload(self) -> dict[str, str | int]:
        """Return the complete retained record, including execution time."""
        return {
            **self.identity_payload(),
            "evidence_id": self.evidence_id,
            "executed_at_ns": self.executed_at_ns,
        }


def create_evidence_record(
    *,
    chunk: str,
    subsystem: str,
    category: EvidenceCategory,
    test_or_audit_id: str,
    executed_at_ns: int,
    repository_commit: str,
    input_snapshot_id: str,
    result: EvidenceResult,
    severity: EvidenceSeverity,
    severity_justification: str,
    diagnostic: str,
    artifact_location: str,
) -> EvidenceRecord:
    """Construct an evidence record with its canonical SHA-256 identity."""
    payload = _identity_payload(
        chunk=chunk,
        subsystem=subsystem,
        category=category,
        test_or_audit_id=test_or_audit_id,
        repository_commit=repository_commit,
        input_snapshot_id=input_snapshot_id,
        result=result,
        severity=severity,
        severity_justification=severity_justification,
        diagnostic=diagnostic,
        artifact_location=artifact_location,
    )
    evidence_id = sha256_bytes(canonical_json_bytes(payload))
    return EvidenceRecord(
        evidence_id=evidence_id,
        chunk=chunk,
        subsystem=subsystem,
        category=category,
        test_or_audit_id=test_or_audit_id,
        executed_at_ns=executed_at_ns,
        repository_commit=repository_commit,
        input_snapshot_id=input_snapshot_id,
        result=result,
        severity=severity,
        severity_justification=severity_justification,
        diagnostic=diagnostic,
        artifact_location=artifact_location,
    )
