"""Read-only temporal integrity audits for point-in-time research records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.data.storage.pit import PITCandidate
from momentum_research_lab.domain.enums import AvailabilityBasis
from momentum_research_lab.domain.events import EventEnvelope
from momentum_research_lab.domain.market_data import DailyBar
from momentum_research_lab.domain.orders import Fill, OrderIntent
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.strategies.results import StrategyDecision

_DAY_NS = 86_400_000_000_000


class TemporalAuditStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INDETERMINATE = "INDETERMINATE"


class TemporalSeverity(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"


class TemporalFindingCode(StrEnum):
    OBSERVATION_AFTER_DECISION = "OBSERVATION_AFTER_DECISION"
    AVAILABILITY_AFTER_DECISION = "AVAILABILITY_AFTER_DECISION"
    COMPUTATION_AFTER_DECISION = "COMPUTATION_AFTER_DECISION"
    UNKNOWN_AVAILABILITY_BASIS = "UNKNOWN_AVAILABILITY_BASIS"
    MISSING_AVAILABILITY_EVIDENCE = "MISSING_AVAILABILITY_EVIDENCE"
    FUTURE_SOURCE_PUBLICATION = "FUTURE_SOURCE_PUBLICATION"
    RECORD_NOT_VALID_AT_DECISION = "RECORD_NOT_VALID_AT_DECISION"
    UNKNOWN_KNOWLEDGE_TIME = "UNKNOWN_KNOWLEDGE_TIME"
    KNOWLEDGE_AFTER_DECISION = "KNOWLEDGE_AFTER_DECISION"
    INGESTION_AFTER_SNAPSHOT = "INGESTION_AFTER_SNAPSHOT"
    EVENT_AVAILABILITY_UNKNOWN = "EVENT_AVAILABILITY_UNKNOWN"
    EVENT_BARRIER_UNKNOWN = "EVENT_BARRIER_UNKNOWN"
    EVENT_BARRIER_BEFORE_AVAILABILITY = "EVENT_BARRIER_BEFORE_AVAILABILITY"
    EVENT_BARRIER_AFTER_DECISION = "EVENT_BARRIER_AFTER_DECISION"
    EXECUTION_BEFORE_DECISION = "EXECUTION_BEFORE_DECISION"
    EXECUTION_BOUNDARY_MISMATCH = "EXECUTION_BOUNDARY_MISMATCH"
    EXECUTION_NOT_STRICTLY_AFTER_DECISION = "EXECUTION_NOT_STRICTLY_AFTER_DECISION"
    FILL_BEFORE_EXECUTION = "FILL_BEFORE_EXECUTION"
    FILL_BEFORE_DECISION = "FILL_BEFORE_DECISION"
    INTENT_EXECUTION_TIME_UNKNOWN = "INTENT_EXECUTION_TIME_UNKNOWN"


@dataclass(frozen=True, slots=True)
class TemporalFinding:
    code: TemporalFindingCode
    subject_id: str
    status: TemporalAuditStatus
    severity: TemporalSeverity
    expected_timestamp_ns: int | None
    observed_timestamp_ns: int | None
    diagnostic: str

    def __post_init__(self) -> None:
        if not self.subject_id.strip() or not self.diagnostic.strip():
            raise ValueError("temporal finding identity and diagnostic must be nonempty")


@dataclass(frozen=True, slots=True)
class TemporalAuditReport:
    subject_id: str
    status: TemporalAuditStatus
    findings: tuple[TemporalFinding, ...]

    def __post_init__(self) -> None:
        if not self.subject_id.strip():
            raise ValueError("temporal audit subject must be nonempty")
        if self.status is TemporalAuditStatus.PASS and self.findings:
            raise ValueError("passing temporal audit cannot contain findings")
        if self.status is TemporalAuditStatus.FAIL and not any(
            item.status is TemporalAuditStatus.FAIL for item in self.findings
        ):
            raise ValueError("failed temporal audit requires a failing finding")
        if self.status is TemporalAuditStatus.INDETERMINATE and not any(
            item.status is TemporalAuditStatus.INDETERMINATE for item in self.findings
        ):
            raise ValueError("indeterminate temporal audit requires an indeterminate finding")

    @property
    def passed(self) -> bool:
        return self.status is TemporalAuditStatus.PASS


class TemporalIntegrityAuditor:
    """Pure auditor: it reads immutable records and never changes source state."""

    @staticmethod
    def _report(subject_id: str, findings: list[TemporalFinding]) -> TemporalAuditReport:
        ordered = tuple(
            sorted(
                findings,
                key=lambda item: (
                    item.code.value,
                    item.subject_id,
                    -1 if item.expected_timestamp_ns is None else item.expected_timestamp_ns,
                    -1 if item.observed_timestamp_ns is None else item.observed_timestamp_ns,
                ),
            )
        )
        if any(item.status is TemporalAuditStatus.FAIL for item in ordered):
            status = TemporalAuditStatus.FAIL
        elif any(item.status is TemporalAuditStatus.INDETERMINATE for item in ordered):
            status = TemporalAuditStatus.INDETERMINATE
        else:
            status = TemporalAuditStatus.PASS
        return TemporalAuditReport(subject_id, status, ordered)

    @staticmethod
    def _finding(
        code: TemporalFindingCode,
        subject_id: str,
        status: TemporalAuditStatus,
        severity: TemporalSeverity,
        expected: int | None,
        observed: int | None,
        diagnostic: str,
    ) -> TemporalFinding:
        return TemporalFinding(code, subject_id, status, severity, expected, observed, diagnostic)

    def audit_feature_result(
        self, result: FeatureResult, *, decision_ts_ns: TimestampNs
    ) -> TemporalAuditReport:
        subject = f"feature:{result.feature_id}:{result.instrument_id}"
        findings: list[TemporalFinding] = []
        for field_name, timestamp, code in (
            (
                "observation",
                result.observation_ts_ns,
                TemporalFindingCode.OBSERVATION_AFTER_DECISION,
            ),
            (
                "availability",
                result.available_at_ns,
                TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
            ),
            (
                "computation",
                result.computed_at_ns,
                TemporalFindingCode.COMPUTATION_AFTER_DECISION,
            ),
        ):
            if timestamp.value > decision_ts_ns.value:
                findings.append(
                    self._finding(
                        code,
                        subject,
                        TemporalAuditStatus.FAIL,
                        TemporalSeverity.CRITICAL,
                        decision_ts_ns.value,
                        timestamp.value,
                        f"feature {field_name} timestamp is later than the decision boundary",
                    )
                )
        return self._report(subject, findings)

    def audit_daily_bar(
        self, bar: DailyBar, *, decision_ts_ns: TimestampNs
    ) -> TemporalAuditReport:
        subject = f"bar:{bar.instrument_id}:{bar.bar_end_ns.value}"
        findings: list[TemporalFinding] = []
        if bar.bar_end_ns.value > decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.OBSERVATION_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    bar.bar_end_ns.value,
                    "completed bar boundary is later than the decision",
                )
            )
        if bar.available_at_ns.value > decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    bar.available_at_ns.value,
                    "bar was not logically available by the decision",
                )
            )
        if bar.availability_basis is AvailabilityBasis.UNKNOWN:
            findings.append(
                self._finding(
                    TemporalFindingCode.UNKNOWN_AVAILABILITY_BASIS,
                    subject,
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.HIGH,
                    None,
                    bar.available_at_ns.value,
                    "bar availability timestamp has no source or modeled evidence basis",
                )
            )
        elif bar.availability_basis is AvailabilityBasis.SOURCE:
            published = bar.source_published_at_ns
            if published is None:
                findings.append(
                    self._finding(
                        TemporalFindingCode.MISSING_AVAILABILITY_EVIDENCE,
                        subject,
                        TemporalAuditStatus.INDETERMINATE,
                        TemporalSeverity.HIGH,
                        None,
                        None,
                        "SOURCE availability is missing its source publication timestamp",
                    )
                )
            elif published.value > decision_ts_ns.value:
                findings.append(
                    self._finding(
                        TemporalFindingCode.FUTURE_SOURCE_PUBLICATION,
                        subject,
                        TemporalAuditStatus.FAIL,
                        TemporalSeverity.CRITICAL,
                        decision_ts_ns.value,
                        published.value,
                        "source publication occurred after the decision",
                    )
                )
        elif bar.availability_basis is AvailabilityBasis.MODELED:
            if not bar.availability_model_id or not bar.availability_model_parameters:
                findings.append(
                    self._finding(
                        TemporalFindingCode.MISSING_AVAILABILITY_EVIDENCE,
                        subject,
                        TemporalAuditStatus.INDETERMINATE,
                        TemporalSeverity.HIGH,
                        None,
                        bar.available_at_ns.value,
                        "MODELED availability is missing model identity or parameters",
                    )
                )
        return self._report(subject, findings)

    def audit_pit_candidate(
        self,
        candidate: PITCandidate[object],
        *,
        decision_ts_ns: TimestampNs,
        snapshot_cutoff_ns: TimestampNs,
    ) -> TemporalAuditReport:
        subject = f"pit:{candidate.record_type}:{candidate.instrument_id}:{candidate.revision_seq}"
        findings: list[TemporalFinding] = []
        if candidate.valid_from_ns.value > decision_ts_ns.value or (
            candidate.valid_to_ns is not None
            and decision_ts_ns.value >= candidate.valid_to_ns.value
        ):
            findings.append(
                self._finding(
                    TemporalFindingCode.RECORD_NOT_VALID_AT_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.HIGH,
                    decision_ts_ns.value,
                    candidate.valid_from_ns.value,
                    "record validity interval does not contain the decision timestamp",
                )
            )
        if candidate.knowledge_ts_ns is None:
            findings.append(
                self._finding(
                    TemporalFindingCode.UNKNOWN_KNOWLEDGE_TIME,
                    subject,
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.HIGH,
                    decision_ts_ns.value,
                    None,
                    "PIT candidate has no knowledge timestamp",
                )
            )
        elif candidate.knowledge_ts_ns.value > decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.KNOWLEDGE_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    candidate.knowledge_ts_ns.value,
                    "record knowledge timestamp is later than the decision",
                )
            )
        if candidate.as_of_ingest_ns.value > snapshot_cutoff_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.INGESTION_AFTER_SNAPSHOT,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.HIGH,
                    snapshot_cutoff_ns.value,
                    candidate.as_of_ingest_ns.value,
                    "record logical ingestion timestamp is after the immutable snapshot cutoff",
                )
            )
        return self._report(subject, findings)

    def audit_event(
        self, event: EventEnvelope, *, decision_ts_ns: TimestampNs
    ) -> TemporalAuditReport:
        subject = f"event:{event.event_id}"
        findings: list[TemporalFinding] = []
        if event.available_at_ns is None:
            findings.append(
                self._finding(
                    TemporalFindingCode.EVENT_AVAILABILITY_UNKNOWN,
                    subject,
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.HIGH,
                    decision_ts_ns.value,
                    None,
                    "event has no logical availability timestamp",
                )
            )
        elif event.available_at_ns.value > decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.AVAILABILITY_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    event.available_at_ns.value,
                    "event became logically available after the decision",
                )
            )
        if event.barrier_ts_ns is None:
            findings.append(
                self._finding(
                    TemporalFindingCode.EVENT_BARRIER_UNKNOWN,
                    subject,
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.MEDIUM,
                    None,
                    None,
                    "event has no scheduler barrier timestamp",
                )
            )
        elif event.barrier_ts_ns.value > decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.EVENT_BARRIER_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    event.barrier_ts_ns.value,
                    "event processing barrier is later than the decision",
                )
            )
        elif (
            event.available_at_ns is not None
            and event.barrier_ts_ns.value < event.available_at_ns.value
        ):
            findings.append(
                self._finding(
                    TemporalFindingCode.EVENT_BARRIER_BEFORE_AVAILABILITY,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    event.available_at_ns.value,
                    event.barrier_ts_ns.value,
                    "event processing barrier precedes logical availability",
                )
            )
        return self._report(subject, findings)

    def audit_strategy_decision(self, decision: StrategyDecision) -> TemporalAuditReport:
        subject = f"decision:{decision.decision_id}"
        return self._audit_execution_boundary(
            subject,
            decision.decision_ts_ns,
            decision.eligible_execution_ts_ns,
            strictly_after=False,
        )

    def audit_order_intent(self, intent: OrderIntent) -> TemporalAuditReport:
        subject = f"order:{intent.order_id}"
        if intent.eligible_execution_timestamp_ns is None:
            finding = self._finding(
                TemporalFindingCode.INTENT_EXECUTION_TIME_UNKNOWN,
                subject,
                TemporalAuditStatus.INDETERMINATE,
                TemporalSeverity.HIGH,
                None,
                None,
                "order intent has no explicit execution eligibility timestamp",
            )
            return self._report(subject, [finding])
        return self._audit_execution_boundary(
            subject,
            intent.decision_ts_ns,
            intent.eligible_execution_timestamp_ns,
            strictly_after=True,
        )

    def audit_fill(self, fill: Fill, intent: OrderIntent) -> TemporalAuditReport:
        subject = f"fill:{fill.fill_id}"
        findings: list[TemporalFinding] = []
        eligible = intent.eligible_execution_timestamp_ns
        if eligible is None:
            findings.append(
                self._finding(
                    TemporalFindingCode.INTENT_EXECUTION_TIME_UNKNOWN,
                    subject,
                    TemporalAuditStatus.INDETERMINATE,
                    TemporalSeverity.HIGH,
                    None,
                    fill.execution_ts_ns.value,
                    "fill cannot be verified: intent has no execution boundary",
                )
            )
        elif fill.execution_ts_ns.value < eligible.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.FILL_BEFORE_EXECUTION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    eligible.value,
                    fill.execution_ts_ns.value,
                    "fill occurred before the order's eligible execution opportunity",
                )
            )
        if fill.execution_ts_ns.value < intent.decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.FILL_BEFORE_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    intent.decision_ts_ns.value,
                    fill.execution_ts_ns.value,
                    "fill occurred before the strategy decision",
                )
            )
        return self._report(subject, findings)

    def _audit_execution_boundary(
        self,
        subject: str,
        decision_ts_ns: TimestampNs,
        eligible_execution_ts_ns: TimestampNs,
        *,
        strictly_after: bool,
    ) -> TemporalAuditReport:
        findings: list[TemporalFinding] = []
        expected = self.next_utc_daily_open(decision_ts_ns)
        if eligible_execution_ts_ns.value < decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.EXECUTION_BEFORE_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    decision_ts_ns.value,
                    eligible_execution_ts_ns.value,
                    "execution eligibility precedes the decision",
                )
            )
        if eligible_execution_ts_ns.value != expected.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.EXECUTION_BOUNDARY_MISMATCH,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.CRITICAL,
                    expected.value,
                    eligible_execution_ts_ns.value,
                    "execution eligibility differs from independent next UTC daily open",
                )
            )
        if strictly_after and eligible_execution_ts_ns.value <= decision_ts_ns.value:
            findings.append(
                self._finding(
                    TemporalFindingCode.EXECUTION_NOT_STRICTLY_AFTER_DECISION,
                    subject,
                    TemporalAuditStatus.FAIL,
                    TemporalSeverity.HIGH,
                    decision_ts_ns.value + 1,
                    eligible_execution_ts_ns.value,
                    "order intent eligibility must be strictly after decision time",
                )
            )
        return self._report(subject, findings)

    @staticmethod
    def next_utc_daily_open(decision_ts_ns: TimestampNs) -> TimestampNs:
        """Independent ceiling to the next UTC daily boundary."""
        quotient, remainder = divmod(decision_ts_ns.value, _DAY_NS)
        boundary = quotient * _DAY_NS if remainder == 0 else (quotient + 1) * _DAY_NS
        return TimestampNs(boundary)
