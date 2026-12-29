"""Deterministic release certification and immutable technical manifests."""

from __future__ import annotations

import math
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
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_DEFAULT_REQUIRED_CATEGORIES = tuple(EvidenceCategory)
_BLOCKING_SEVERITIES = frozenset({EvidenceSeverity.CRITICAL, EvidenceSeverity.HIGH})
_REPORT_HEADINGS = (
    "Executive summary",
    "Architecture verification",
    "Mathematical verification",
    "Temporal integrity results",
    "Accounting reconciliation",
    "Robustness findings",
    "Reproducibility findings",
    "Test suite results",
    "Coverage statistics",
    "Static analysis results",
    "Performance benchmarks",
    "Known limitations",
    "Outstanding defects",
    "Release decision",
    "Supporting evidence references",
)


class ReleaseStatus(StrEnum):
    """Formal release decision states from the Stage 8.6 specification."""

    NOT_EVALUATED = "NOT_EVALUATED"
    IN_PROGRESS = "IN_PROGRESS"
    BLOCKED = "BLOCKED"
    REJECTED = "REJECTED"
    CONDITIONAL = "CONDITIONAL"
    CERTIFIED = "CERTIFIED"


@dataclass(frozen=True, slots=True)
class CertificationFinding:
    """One deterministic release observation."""

    code: str
    severity: EvidenceSeverity
    diagnostic: str
    evidence_id: str | None = None

    def __post_init__(self) -> None:
        if not self.code.strip() or not self.diagnostic.strip():
            raise ValueError("certification finding code and diagnostic must be nonempty")


@dataclass(frozen=True, slots=True)
class ReleaseManifest:
    """Immutable release decision and complete technical report."""

    schema_version: int
    project_identifier: str
    stage_identifier: str
    repository_commit: str
    release_candidate_id: str
    python_compatibility_matrix: tuple[str, ...]
    dependency_lock_sha256: str
    configuration_fingerprints: tuple[str, ...]
    dataset_identifiers: tuple[str, ...]
    evidence_snapshot_sha256: str
    evidence_ids: tuple[str, ...]
    test_results: tuple[tuple[str, str], ...]
    coverage_results: tuple[tuple[str, float], ...]
    static_analysis_results: tuple[tuple[str, str], ...]
    known_limitations: tuple[str, ...]
    outstanding_defects: tuple[str, ...]
    evaluated_at_ns: int
    max_evidence_age_ns: int
    required_categories: tuple[EvidenceCategory, ...]
    status: ReleaseStatus
    findings: tuple[CertificationFinding, ...]
    report_sections: tuple[tuple[str, str], ...]
    manifest_sha256: str

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported release manifest schema")
        if not self.project_identifier.strip() or not self.stage_identifier.strip():
            raise ValueError("project and stage identifiers must be nonempty")
        if not self.release_candidate_id.strip():
            raise ValueError("release candidate identifier must be nonempty")
        if not _GIT_SHA.fullmatch(self.repository_commit):
            raise ValueError("release repository commit must be a full lowercase Git SHA")
        incomplete_status = self.status in {
            ReleaseStatus.NOT_EVALUATED,
            ReleaseStatus.IN_PROGRESS,
            ReleaseStatus.BLOCKED,
            ReleaseStatus.REJECTED,
        }
        if self.dependency_lock_sha256 and not _SHA256.fullmatch(self.dependency_lock_sha256):
            raise ValueError("dependency lock identity must be lowercase SHA-256")
        if not self.dependency_lock_sha256 and not incomplete_status:
            raise ValueError("dependency lock identity must be lowercase SHA-256")
        if not _SHA256.fullmatch(self.evidence_snapshot_sha256):
            raise ValueError("evidence snapshot identity must be lowercase SHA-256")
        if (
            isinstance(self.evaluated_at_ns, bool)
            or not isinstance(self.evaluated_at_ns, int)
            or isinstance(self.max_evidence_age_ns, bool)
            or not isinstance(self.max_evidence_age_ns, int)
            or self.evaluated_at_ns < 0
            or self.max_evidence_age_ns < 0
        ):
            raise ValueError(
                "release evaluation time and evidence age must be nonnegative integers"
            )
        if not self.python_compatibility_matrix and not incomplete_status:
            raise ValueError("Python compatibility matrix must be explicit")
        if any(not item.strip() for item in self.python_compatibility_matrix):
            raise ValueError("Python compatibility matrix entries must be nonempty")
        if any(not _SHA256.fullmatch(x) for x in self.configuration_fingerprints):
            raise ValueError("configuration fingerprints must contain SHA-256 identities")
        if not self.configuration_fingerprints and not incomplete_status:
            raise ValueError("configuration fingerprints must contain SHA-256 identities")
        if any(not item.strip() for item in self.dataset_identifiers):
            raise ValueError("dataset identifiers must be nonempty")
        if not self.dataset_identifiers and not incomplete_status:
            raise ValueError(
                "dataset identifiers must be explicit, including a not-applicable reason"
            )
        if self.python_compatibility_matrix != tuple(sorted(set(self.python_compatibility_matrix))):
            raise ValueError("Python compatibility matrix must be unique and sorted")
        if self.configuration_fingerprints != tuple(sorted(set(self.configuration_fingerprints))):
            raise ValueError("configuration fingerprints must be unique and sorted")
        if self.dataset_identifiers != tuple(sorted(set(self.dataset_identifiers))):
            raise ValueError("dataset identifiers must be unique and sorted")
        if self.evidence_ids != tuple(sorted(set(self.evidence_ids))):
            raise ValueError("evidence identifiers must be unique and sorted")
        if self.required_categories != tuple(
            sorted(set(self.required_categories), key=lambda x: x.value)
        ):
            raise ValueError("required evidence categories must be unique and sorted")
        if self.test_results != tuple(sorted(self.test_results)):
            raise ValueError("test results must be canonically sorted")
        if self.coverage_results != tuple(sorted(self.coverage_results)):
            raise ValueError("coverage results must be canonically sorted")
        if any(
            not math.isfinite(value) or value < 0 or value > 100
            for _, value in self.coverage_results
        ):
            raise ValueError("coverage percentages must be finite values from 0 to 100")
        if self.static_analysis_results != tuple(sorted(self.static_analysis_results)):
            raise ValueError("static-analysis results must be canonically sorted")
        if tuple(name for name, _ in self.report_sections) != _REPORT_HEADINGS:
            raise ValueError("technical report must contain all 15 required sections in order")
        if any(not body.strip() for _, body in self.report_sections):
            raise ValueError("technical report sections must be explicit and nonempty")
        if self.manifest_sha256 != sha256_bytes(canonical_json_bytes(self._payload())):
            raise ValueError("release manifest digest does not match canonical content")

    def _payload(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "project_identifier": self.project_identifier,
            "stage_identifier": self.stage_identifier,
            "repository_commit": self.repository_commit,
            "release_candidate_id": self.release_candidate_id,
            "python_compatibility_matrix": self.python_compatibility_matrix,
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "configuration_fingerprints": self.configuration_fingerprints,
            "dataset_identifiers": self.dataset_identifiers,
            "evidence_snapshot_sha256": self.evidence_snapshot_sha256,
            "evidence_ids": self.evidence_ids,
            "test_results": self.test_results,
            "coverage_results": self.coverage_results,
            "static_analysis_results": self.static_analysis_results,
            "known_limitations": self.known_limitations,
            "outstanding_defects": self.outstanding_defects,
            "evaluated_at_ns": self.evaluated_at_ns,
            "max_evidence_age_ns": self.max_evidence_age_ns,
            "required_categories": tuple(x.value for x in self.required_categories),
            "status": self.status.value,
            "findings": tuple(
                {
                    "code": f.code,
                    "severity": f.severity.value,
                    "diagnostic": f.diagnostic,
                    "evidence_id": f.evidence_id,
                }
                for f in self.findings
            ),
            "report_sections": self.report_sections,
        }

    def to_bytes(self) -> bytes:
        """Return canonical machine-readable release-manifest bytes."""
        return canonical_json_bytes(self._payload())

    def to_markdown(self) -> str:
        """Render the full 15-section report from this exact decision."""
        lines = [
            "# Stage 8 Final Technical Report",
            "",
            f"- **Decision:** {self.status.value}",
            f"- **Project:** {self.project_identifier}",
            f"- **Stage:** {self.stage_identifier}",
            f"- **Release candidate:** {self.release_candidate_id}",
            f"- **Repository commit:** {self.repository_commit}",
            f"- **Evidence snapshot SHA-256:** {self.evidence_snapshot_sha256}",
            f"- **Manifest SHA-256:** {self.manifest_sha256}",
            f"- **Certification timestamp (UTC epoch ns):** {self.evaluated_at_ns}",
            "",
        ]
        for heading, body in self.report_sections:
            lines.extend([f"## {heading}", "", body, ""])
        lines.extend(["## Certification findings", ""])
        if not self.findings:
            lines.append("No unresolved certification findings.")
        else:
            for finding in self.findings:
                suffix = f" (evidence ID: {finding.evidence_id})" if finding.evidence_id else ""
                lines.append(
                    f"- **{finding.severity.value} — {finding.code}:** {finding.diagnostic}{suffix}"
                )
        return "\n".join(lines) + "\n"


def _report_sections(
    *,
    status: ReleaseStatus,
    findings: tuple[CertificationFinding, ...],
    evidence_ids: tuple[str, ...],
    test_results: tuple[tuple[str, str], ...],
    coverage_results: tuple[tuple[str, float], ...],
    static_analysis_results: tuple[tuple[str, str], ...],
    known_limitations: tuple[str, ...],
    outstanding_defects: tuple[str, ...],
    supplied: tuple[tuple[str, str], ...],
) -> tuple[tuple[str, str], ...]:
    supplied_map = dict(supplied)
    if set(supplied_map) - set(_REPORT_HEADINGS):
        raise ValueError("technical report contains an unknown section")
    findings_text = (
        "\n".join(f"- {x.severity.value} {x.code}: {x.diagnostic}" for x in findings)
        or "No unresolved findings."
    )
    defaults = {
        "Executive summary": (
            f"Release decision: {status.value}. Decision is derived from the immutable "
            "evidence snapshot, completeness, severity and freshness policy."
        ),
        "Architecture verification": "NOT_RECORDED: architecture evidence was not supplied.",
        "Mathematical verification": (
            "NOT_RECORDED: mathematical verification detail was not supplied."
        ),
        "Temporal integrity results": (
            "NOT_RECORDED: temporal verification detail was not supplied."
        ),
        "Accounting reconciliation": (
            "NOT_RECORDED: accounting reconciliation detail was not supplied."
        ),
        "Robustness findings": "NOT_RECORDED: robustness evidence was not supplied.",
        "Reproducibility findings": "NOT_RECORDED: reproducibility detail was not supplied.",
        "Test suite results": (
            "\n".join(f"- {n}: {v}" for n, v in test_results)
            or "NOT_RECORDED: no test results supplied."
        ),
        "Coverage statistics": (
            "\n".join(f"- {n}: {v:.2f}%" for n, v in coverage_results)
            or "NOT_RECORDED: no coverage results supplied."
        ),
        "Static analysis results": (
            "\n".join(f"- {n}: {v}" for n, v in static_analysis_results)
            or "NOT_RECORDED: no static-analysis results supplied."
        ),
        "Performance benchmarks": (
            "NOT_RUN: no benchmark evidence supplied; no performance threshold is inferred."
        ),
        "Known limitations": "\n".join(f"- {x}" for x in known_limitations) or "None recorded.",
        "Outstanding defects": "\n".join(f"- {x}" for x in outstanding_defects) or "None recorded.",
        "Release decision": f"{status.value}\n\n{findings_text}",
        "Supporting evidence references": (
            "\n".join(f"- {x}" for x in evidence_ids) or "No evidence identifiers recorded."
        ),
    }
    return tuple((name, supplied_map.get(name, defaults[name])) for name in _REPORT_HEADINGS)


def certify_release(
    snapshot: EvidenceSnapshot,
    *,
    repository_commit: str,
    evaluated_at_ns: int,
    max_evidence_age_ns: int,
    project_identifier: str = "momentum-research-lab",
    stage_identifier: str = "8",
    release_candidate_id: str = "UNASSIGNED",
    python_compatibility_matrix: tuple[str, ...] = (),
    dependency_lock_sha256: str = "",
    configuration_fingerprints: tuple[str, ...] = (),
    dataset_identifiers: tuple[str, ...] = (),
    test_results: tuple[tuple[str, str], ...] = (),
    coverage_results: tuple[tuple[str, float], ...] = (),
    static_analysis_results: tuple[tuple[str, str], ...] = (),
    known_limitations: tuple[str, ...] = (),
    outstanding_defects: tuple[str, ...] = (),
    report_sections: tuple[tuple[str, str], ...] = (),
    required_categories: tuple[EvidenceCategory, ...] = _DEFAULT_REQUIRED_CATEGORIES,
) -> ReleaseManifest:
    """Evaluate evidence completeness, severity, freshness and manifest completeness."""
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
    if any(not isinstance(x, EvidenceCategory) for x in required_categories):
        raise ValueError("required categories must use EvidenceCategory values")
    categories = tuple(sorted(set(required_categories), key=lambda x: x.value))
    findings: list[CertificationFinding] = []
    if not snapshot.records:
        findings.append(
            CertificationFinding(
                "NO_EVIDENCE",
                EvidenceSeverity.HIGH,
                "The evidence registry is empty.",
            )
        )

    for record in snapshot.records:
        if record.repository_commit != repository_commit:
            findings.append(
                CertificationFinding(
                    "COMMIT_MISMATCH",
                    EvidenceSeverity.HIGH,
                    "Evidence was produced for a different repository commit.",
                    record.evidence_id,
                )
            )
        if record.executed_at_ns > evaluated_at_ns:
            findings.append(
                CertificationFinding(
                    "EVIDENCE_FROM_FUTURE",
                    EvidenceSeverity.HIGH,
                    "Evidence timestamp is later than certification time.",
                    record.evidence_id,
                )
            )
        elif (
            evaluated_at_ns - record.executed_at_ns > max_evidence_age_ns
            and record.category in categories
            and record.result is EvidenceResult.PASS
        ):
            findings.append(
                CertificationFinding(
                    "STALE_REQUIRED_EVIDENCE",
                    EvidenceSeverity.HIGH,
                    f"Passing {record.category.value} evidence exceeds the freshness window.",
                    record.evidence_id,
                )
            )
        if record.result is not EvidenceResult.PASS:
            findings.append(
                CertificationFinding(
                    f"UNRESOLVED_{record.result.value}",
                    record.severity,
                    record.diagnostic,
                    record.evidence_id,
                )
            )

    missing_categories = []
    for category in categories:
        passing = any(
            r.category is category
            and r.repository_commit == repository_commit
            and r.result is EvidenceResult.PASS
            and r.executed_at_ns <= evaluated_at_ns
            and evaluated_at_ns - r.executed_at_ns <= max_evidence_age_ns
            for r in snapshot.records
        )
        if not passing:
            missing_categories.append(category)
            findings.append(
                CertificationFinding(
                    "MISSING_REQUIRED_CATEGORY",
                    EvidenceSeverity.HIGH,
                    f"No fresh passing evidence exists for required category {category.value}.",
                )
            )

    missing_metadata = []
    if not python_compatibility_matrix:
        missing_metadata.append("Python compatibility matrix")
    if not _SHA256.fullmatch(dependency_lock_sha256):
        missing_metadata.append("dependency-lock SHA-256")
    if not configuration_fingerprints:
        missing_metadata.append("configuration fingerprints")
    if not dataset_identifiers:
        missing_metadata.append("dataset identifiers")
    if not test_results:
        missing_metadata.append("test results")
    if not coverage_results:
        missing_metadata.append("coverage results")
    if not static_analysis_results:
        missing_metadata.append("static-analysis results")
    if missing_metadata:
        findings.append(
            CertificationFinding(
                "INCOMPLETE_RELEASE_MANIFEST",
                EvidenceSeverity.MEDIUM,
                "Release manifest is missing: " + ", ".join(missing_metadata) + ".",
            )
        )

    if any(not item.strip() for item in (*known_limitations, *outstanding_defects)):
        raise ValueError("known limitations and outstanding defects must be nonempty")
    if outstanding_defects:
        findings.append(
            CertificationFinding(
                "UNRESOLVED_OUTSTANDING_DEFECTS",
                EvidenceSeverity.HIGH,
                f"{len(set(outstanding_defects))} outstanding defect(s) remain unresolved.",
            )
        )

    ordered = tuple(
        sorted(
            findings,
            key=lambda x: (
                x.severity.value,
                x.code,
                x.evidence_id or "",
                x.diagnostic,
            ),
        )
    )
    if not snapshot.records:
        status = ReleaseStatus.NOT_EVALUATED
    elif any(
        x.severity is EvidenceSeverity.CRITICAL and x.code == "UNRESOLVED_FAIL" for x in ordered
    ):
        status = ReleaseStatus.REJECTED
    elif any(
        x.severity in _BLOCKING_SEVERITIES
        and x.code not in {"MISSING_REQUIRED_CATEGORY", "NO_EVIDENCE"}
        for x in ordered
    ):
        status = ReleaseStatus.BLOCKED
    elif missing_categories or missing_metadata:
        status = ReleaseStatus.IN_PROGRESS
    elif any(
        x.severity is EvidenceSeverity.MEDIUM and x.code.startswith("UNRESOLVED_") for x in ordered
    ):
        status = ReleaseStatus.CONDITIONAL
    else:
        status = ReleaseStatus.CERTIFIED

    evidence_ids = tuple(sorted(r.evidence_id for r in snapshot.records))
    python_matrix = tuple(sorted(set(python_compatibility_matrix)))
    configs = tuple(sorted(set(configuration_fingerprints)))
    datasets = tuple(sorted(set(dataset_identifiers)))
    tests = tuple(sorted(test_results))
    coverage = tuple(sorted(coverage_results))
    static = tuple(sorted(static_analysis_results))
    limitations = tuple(sorted(set(known_limitations)))
    defects = tuple(sorted(set(outstanding_defects)))
    sections = _report_sections(
        status=status,
        findings=ordered,
        evidence_ids=evidence_ids,
        test_results=tests,
        coverage_results=coverage,
        static_analysis_results=static,
        known_limitations=limitations,
        outstanding_defects=defects,
        supplied=report_sections,
    )
    payload = {
        "schema_version": 1,
        "project_identifier": project_identifier,
        "stage_identifier": stage_identifier,
        "repository_commit": repository_commit,
        "release_candidate_id": release_candidate_id,
        "python_compatibility_matrix": python_matrix,
        "dependency_lock_sha256": dependency_lock_sha256,
        "configuration_fingerprints": configs,
        "dataset_identifiers": datasets,
        "evidence_snapshot_sha256": snapshot.snapshot_sha256,
        "evidence_ids": evidence_ids,
        "test_results": tests,
        "coverage_results": coverage,
        "static_analysis_results": static,
        "known_limitations": limitations,
        "outstanding_defects": defects,
        "evaluated_at_ns": evaluated_at_ns,
        "max_evidence_age_ns": max_evidence_age_ns,
        "required_categories": tuple(x.value for x in categories),
        "status": status.value,
        "findings": tuple(
            {
                "code": x.code,
                "severity": x.severity.value,
                "diagnostic": x.diagnostic,
                "evidence_id": x.evidence_id,
            }
            for x in ordered
        ),
        "report_sections": sections,
    }
    digest = sha256_bytes(canonical_json_bytes(payload))
    return ReleaseManifest(
        schema_version=1,
        project_identifier=project_identifier,
        stage_identifier=stage_identifier,
        repository_commit=repository_commit,
        release_candidate_id=release_candidate_id,
        python_compatibility_matrix=python_matrix,
        dependency_lock_sha256=dependency_lock_sha256,
        configuration_fingerprints=configs,
        dataset_identifiers=datasets,
        evidence_snapshot_sha256=snapshot.snapshot_sha256,
        evidence_ids=evidence_ids,
        test_results=tests,
        coverage_results=coverage,
        static_analysis_results=static,
        known_limitations=limitations,
        outstanding_defects=defects,
        evaluated_at_ns=evaluated_at_ns,
        max_evidence_age_ns=max_evidence_age_ns,
        required_categories=categories,
        status=status,
        findings=ordered,
        report_sections=sections,
        manifest_sha256=digest,
    )
