"""Deterministic release certification and immutable technical manifests."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.infrastructure.hashing import sha256_bytes
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.verification.evidence import (
    EvidenceCategory,
    EvidenceResult,
    EvidenceSeverity,
)
from momentum_research_lab.verification.registry import EvidenceSnapshot

_GIT_SHA = re.compile(r"^[0-9a-f]{40}$")
_DEFAULT_REQUIRED_CATEGORIES = tuple(EvidenceCategory)
_BLOCKING_SEVERITIES = frozenset(
    {EvidenceSeverity.CRITICAL, EvidenceSeverity.HIGH, EvidenceSeverity.MEDIUM}
)


class ReleaseStatus(StrEnum):
    """Final deterministic release decision."""

    CERTIFIED = "CERTIFIED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class CertificationFinding:
    """One deterministic blocker or non-blocking release observation."""

    code: str
    severity: EvidenceSeverity
    diagnostic: str
    evidence_id: str | None = None

    def __post_init__(self) -> None:
        if not self.code.strip() or not self.diagnostic.strip():
            raise ValueError("certification finding code and diagnostic must be nonempty")


@dataclass(frozen=True, slots=True)
class ReleaseManifest:
    """Immutable release decision bound to one exact evidence snapshot."""

    schema_version: int
    repository_commit: str
    evidence_snapshot_sha256: str
    evaluated_at_ns: int
    max_evidence_age_ns: int
    required_categories: tuple[EvidenceCategory, ...]
    status: ReleaseStatus
    findings: tuple[CertificationFinding, ...]
    manifest_sha256: str

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported release manifest schema")
        if not _GIT_SHA.fullmatch(self.repository_commit):
            raise ValueError("release repository commit must be a full lowercase Git SHA")
        if self.evaluated_at_ns < 0 or self.max_evidence_age_ns < 0:
            raise ValueError("release evaluation time and evidence age must be nonnegative")
        if self.required_categories != tuple(
            sorted(set(self.required_categories), key=lambda item: item.value)
        ):
            raise ValueError("required evidence categories must be unique and sorted")
        expected = sha256_bytes(canonical_json_bytes(self._payload()))
        if self.manifest_sha256 != expected:
            raise ValueError("release manifest digest does not match canonical content")

    def _payload(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "repository_commit": self.repository_commit,
            "evidence_snapshot_sha256": self.evidence_snapshot_sha256,
            "evaluated_at_ns": self.evaluated_at_ns,
            "max_evidence_age_ns": self.max_evidence_age_ns,
            "required_categories": tuple(item.value for item in self.required_categories),
            "status": self.status.value,
            "findings": tuple(
                {
                    "code": finding.code,
                    "severity": finding.severity.value,
                    "diagnostic": finding.diagnostic,
                    "evidence_id": finding.evidence_id,
                }
                for finding in self.findings
            ),
        }

    def to_bytes(self) -> bytes:
        """Return canonical immutable release-manifest bytes."""
        return canonical_json_bytes(self._payload())

    def to_markdown(self) -> str:
        """Render a concise final technical report from this exact decision."""
        lines = [
            "# Release Certification Report",
            "",
            f"- **Decision:** {self.status.value}",
            f"- **Repository commit:** `{self.repository_commit}`",
            f"- **Evidence snapshot SHA-256:** `{self.evidence_snapshot_sha256}`",
            f"- **Manifest SHA-256:** `{self.manifest_sha256}`",
            f"- **Evaluated at (UTC epoch ns):** {self.evaluated_at_ns}",
            "",
            "## Required evidence categories",
            "",
        ]
        lines.extend(f"- {item.value}" for item in self.required_categories)
        lines.extend(["", "## Findings", ""])
        if not self.findings:
            lines.append("No unresolved findings.")
        else:
            for finding in self.findings:
                suffix = f" (evidence `{finding.evidence_id}`)" if finding.evidence_id else ""
                lines.append(
                    f"- **{finding.severity.value} — {finding.code}:** "
                    f"{finding.diagnostic}{suffix}"
                )
        lines.extend(
            [
                "",
                "This report is a deterministic summary of the bound evidence snapshot. "
                "It does not create or upgrade evidence.",
                "",
            ]
        )
        return "\n".join(lines)


def certify_release(
    snapshot: EvidenceSnapshot,
    *,
    repository_commit: str,
    evaluated_at_ns: int,
    max_evidence_age_ns: int,
    required_categories: tuple[EvidenceCategory, ...] = _DEFAULT_REQUIRED_CATEGORIES,
) -> ReleaseManifest:
    """Evaluate evidence completeness, severity and freshness without mutation."""
    if not _GIT_SHA.fullmatch(repository_commit):
        raise ValueError("release repository commit must be a full lowercase Git SHA")
    if (
        isinstance(evaluated_at_ns, bool)
        or not isinstance(evaluated_at_ns, int)
        or evaluated_at_ns < 0
    ):
        raise ValueError("release evaluation timestamp must be nonnegative")
    if (
        isinstance(max_evidence_age_ns, bool)
        or not isinstance(max_evidence_age_ns, int)
        or max_evidence_age_ns < 0
    ):
        raise ValueError("maximum evidence age must be a nonnegative integer")
    if any(not isinstance(item, EvidenceCategory) for item in required_categories):
        raise ValueError("required categories must use EvidenceCategory values")
    categories = tuple(sorted(set(required_categories), key=lambda item: item.value))
    findings: list[CertificationFinding] = []

    for record in snapshot.records:
        if record.executed_at_ns > evaluated_at_ns:
            findings.append(
                CertificationFinding(
                    "EVIDENCE_FROM_FUTURE",
                    EvidenceSeverity.HIGH,
                    "Evidence execution timestamp is later than the certification time.",
                    record.evidence_id,
                )
            )
        elif evaluated_at_ns - record.executed_at_ns > max_evidence_age_ns:
            if record.category in categories and record.result is EvidenceResult.PASS:
                findings.append(
                    CertificationFinding(
                        "STALE_REQUIRED_EVIDENCE",
                        EvidenceSeverity.HIGH,
                        f"Passing {record.category.value} evidence exceeds the freshness window.",
                        record.evidence_id,
                    )
                )
        if record.result is not EvidenceResult.PASS:
            if record.severity in _BLOCKING_SEVERITIES:
                findings.append(
                    CertificationFinding(
                        f"UNRESOLVED_{record.result.value}",
                        record.severity,
                        record.diagnostic,
                        record.evidence_id,
                    )
                )
            else:
                findings.append(
                    CertificationFinding(
                        f"NON_BLOCKING_{record.result.value}",
                        record.severity,
                        record.diagnostic,
                        record.evidence_id,
                    )
                )

    for category in categories:
        passing = tuple(
            record
            for record in snapshot.records
            if record.category is category
            and record.result is EvidenceResult.PASS
            and record.executed_at_ns <= evaluated_at_ns
            and evaluated_at_ns - record.executed_at_ns <= max_evidence_age_ns
        )
        if not passing:
            findings.append(
                CertificationFinding(
                    "MISSING_REQUIRED_CATEGORY",
                    EvidenceSeverity.HIGH,
                    f"No fresh passing evidence exists for required category {category.value}.",
                )
            )

    ordered_findings = tuple(
        sorted(
            findings,
            key=lambda item: (
                item.severity.value,
                item.code,
                item.evidence_id or "",
                item.diagnostic,
            ),
        )
    )
    status = (
        ReleaseStatus.BLOCKED
        if any(item.severity in _BLOCKING_SEVERITIES for item in ordered_findings)
        else ReleaseStatus.CERTIFIED
    )
    payload: dict[str, object] = {
        "schema_version": 1,
        "repository_commit": repository_commit,
        "evidence_snapshot_sha256": snapshot.snapshot_sha256,
        "evaluated_at_ns": evaluated_at_ns,
        "max_evidence_age_ns": max_evidence_age_ns,
        "required_categories": tuple(item.value for item in categories),
        "status": status.value,
        "findings": tuple(
            {
                "code": item.code,
                "severity": item.severity.value,
                "diagnostic": item.diagnostic,
                "evidence_id": item.evidence_id,
            }
            for item in ordered_findings
        ),
    }
    digest = sha256_bytes(canonical_json_bytes(payload))
    return ReleaseManifest(
        schema_version=1,
        repository_commit=repository_commit,
        evidence_snapshot_sha256=snapshot.snapshot_sha256,
        evaluated_at_ns=evaluated_at_ns,
        max_evidence_age_ns=max_evidence_age_ns,
        required_categories=categories,
        status=status,
        findings=ordered_findings,
        manifest_sha256=digest,
    )
