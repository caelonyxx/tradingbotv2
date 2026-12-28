"""Deterministic market-data quality orchestration and acceptance policy."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from momentum_research_lab.data.ingestion.records import ParsedBarCandidate, RejectedSourceRecord
from momentum_research_lab.data.quality.anomalies import (
    AnomalyDisposition,
    AnomalySeverity,
    QualityAnomaly,
    QualityAnomalyCode,
)
from momentum_research_lab.data.quality.gap_detection import detect_missing_intervals
from momentum_research_lab.data.quality.reports import (
    AcceptanceStatus,
    DataQualityReport,
    InstrumentCoverage,
    QualityValidationResult,
    QuarantinedCandidate,
)
from momentum_research_lab.data.quality.rules import QualityRuleSet
from momentum_research_lab.data.quality.validators import validate_candidate
from momentum_research_lab.domain.identifiers import DatasetId, DatasetRevisionId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import Clock, SystemClock


@dataclass(frozen=True, slots=True)
class QualityPolicy:
    rules: QualityRuleSet = QualityRuleSet()
    fail_on_missing_intervals: bool = False
    require_nonempty_dataset: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.rules, QualityRuleSet):
            raise TypeError("rules must be a QualityRuleSet")


class DataQualityEngine:
    """Validate parsed candidates without mutating or repairing source observations."""

    def __init__(self, *, clock: Clock | None = None, policy: QualityPolicy | None = None) -> None:
        self.clock = clock or SystemClock()
        self.policy = policy or QualityPolicy()

    def validate(
        self,
        candidates: tuple[ParsedBarCandidate, ...] | list[ParsedBarCandidate],
        *,
        rejected_source_records: tuple[RejectedSourceRecord, ...] = (),
        dataset_id: DatasetId | None = None,
        revision_id: DatasetRevisionId | None = None,
        expected_start_ns: TimestampNs | None = None,
        expected_end_ns: TimestampNs | None = None,
    ) -> QualityValidationResult:
        source_candidates = tuple(candidates)
        detected_at = self.clock.now_ns()
        anomalies: list[QualityAnomaly] = []
        quarantined: list[QuarantinedCandidate] = []
        accepted: list[ParsedBarCandidate] = []
        invalid_ids: set[int] = set()

        for candidate in source_candidates:
            found = validate_candidate(
                candidate,
                detected_at=detected_at,
                rules=self.policy.rules,
                dataset_id=dataset_id,
            )
            anomalies.extend(found)
            if found:
                quarantined.append(
                    QuarantinedCandidate(
                        candidate,
                        tuple(sorted({item.anomaly_code.value for item in found})),
                    )
                )
                invalid_ids.add(id(candidate))
            else:
                accepted.append(candidate)

        by_key: dict[tuple[str, str, str, int], list[ParsedBarCandidate]] = {}
        for candidate in accepted:
            key = (
                str(candidate.venue_id),
                str(candidate.instrument_id),
                candidate.interval.value,
                candidate.bar_start_ns.value,
            )
            by_key.setdefault(key, []).append(candidate)

        exact_duplicates = 0
        conflicting_duplicates = 0
        suppressed_ids: set[int] = set()
        for group in by_key.values():
            if len(group) < 2:
                continue
            reference = group[0]
            if all(self._same_observation(reference, item) for item in group[1:]):
                for duplicate in group[1:]:
                    exact_duplicates += 1
                    suppressed_ids.add(id(duplicate))
                    anomalies.append(
                        self._make_anomaly(
                            duplicate,
                            QualityAnomalyCode.DUPLICATE_IDENTICAL,
                            "Identical bar key and market values; duplicate suppressed while "
                            "provenance is retained in the report.",
                            detected_at,
                            dataset_id,
                            AnomalySeverity.WARNING,
                            AnomalyDisposition.DUPLICATE_SUPPRESSED,
                        )
                    )
            else:
                conflicting_duplicates += len(group) - 1
                for conflict in group:
                    invalid_ids.add(id(conflict))
                    quarantined.append(
                        QuarantinedCandidate(
                            conflict,
                            (QualityAnomalyCode.DUPLICATE_CONFLICT.value,),
                        )
                    )
                    anomalies.append(
                        self._make_anomaly(
                            conflict,
                            QualityAnomalyCode.DUPLICATE_CONFLICT,
                            "Conflicting observations share the canonical bar identity; "
                            "all members are quarantined.",
                            detected_at,
                            dataset_id,
                            AnomalySeverity.ERROR,
                            AnomalyDisposition.QUARANTINED,
                        )
                    )

        accepted = [
            item
            for item in accepted
            if id(item) not in invalid_ids and id(item) not in suppressed_ids
        ]
        accepted.sort(
            key=lambda item: (
                str(item.venue_id),
                str(item.instrument_id),
                item.interval.value,
                item.bar_start_ns.value,
                str(item.source_id),
                item.source_file,
                item.source_row_number,
            )
        )

        out_of_order = self._count_out_of_order(source_candidates)
        if out_of_order:
            last_by_source: dict[str, ParsedBarCandidate] = {}
            for candidate in source_candidates:
                prior = last_by_source.get(candidate.source_file)
                if prior is not None and candidate.bar_start_ns.value < prior.bar_start_ns.value:
                    anomalies.append(
                        self._make_anomaly(
                            candidate,
                            QualityAnomalyCode.OUT_OF_ORDER_RECORD,
                            "Source rows are not in nondecreasing bar-time order.",
                            detected_at,
                            dataset_id,
                            AnomalySeverity.WARNING,
                            AnomalyDisposition.ACCEPTED_WITH_WARNING,
                        )
                    )
                last_by_source[candidate.source_file] = candidate

        missing = detect_missing_intervals(
            tuple(accepted),
            expected_start_ns=expected_start_ns,
            expected_end_ns=expected_end_ns,
        )
        for gap in missing:
            if source_candidates:
                gap_source_id = source_candidates[0].source_id
            elif rejected_source_records:
                gap_source_id = rejected_source_records[0].source_id
            else:
                continue
            anomaly_id = hashlib.sha256(
                f"MISSING_INTERVAL|{gap.venue_id}|{gap.instrument_id}|{gap.bar_start_ns.value}".encode()
            ).hexdigest()
            anomalies.append(
                QualityAnomaly(
                    anomaly_id,
                    QualityAnomalyCode.MISSING_INTERVAL,
                    AnomalySeverity.WARNING,
                    gap_source_id,
                    dataset_id,
                    gap.instrument_id,
                    "dataset-coverage",
                    1,
                    gap.bar_start_ns,
                    detected_at,
                    "Expected UTC daily interval is absent; no synthetic observation was created.",
                    "coverage",
                    AnomalyDisposition.ACCEPTED_WITH_WARNING,
                )
            )

        instrument_ids = sorted({item.instrument_id for item in accepted}, key=str)
        coverage: list[InstrumentCoverage] = []
        for instrument_id in instrument_ids:
            rows = [item for item in accepted if item.instrument_id == instrument_id]
            gaps = sum(item.instrument_id == instrument_id for item in missing)
            coverage.append(
                InstrumentCoverage(
                    instrument_id,
                    min((item.bar_start_ns for item in rows), key=lambda item: item.value),
                    max((item.bar_start_ns for item in rows), key=lambda item: item.value),
                    len(rows),
                    gaps,
                )
            )

        semantic_invalid = len(invalid_ids)
        invalid_rows = semantic_invalid + len(rejected_source_records)
        has_errors = semantic_invalid > 0 or bool(rejected_source_records)
        incomplete = (
            self.policy.require_nonempty_dataset
            and not accepted
            and not source_candidates
            and not rejected_source_records
        )
        if incomplete:
            status = AcceptanceStatus.INCOMPLETE
        elif has_errors or (self.policy.fail_on_missing_intervals and missing):
            status = AcceptanceStatus.REJECTED
        elif anomalies:
            status = AcceptanceStatus.ACCEPTED_WITH_WARNINGS
        else:
            status = AcceptanceStatus.ACCEPTED

        anomaly_counts: dict[str, int] = {}
        for anomaly in anomalies:
            anomaly_counts[anomaly.anomaly_code.value] = (
                anomaly_counts.get(anomaly.anomaly_code.value, 0) + 1
            )
        timestamps = [item.bar_start_ns for item in accepted]
        report = DataQualityReport(
            dataset_id=dataset_id,
            revision_id=revision_id,
            total_source_rows=len(source_candidates) + len(rejected_source_records),
            valid_rows=len(accepted),
            invalid_rows=invalid_rows,
            quarantined_rows=len(quarantined) + len(rejected_source_records),
            exact_duplicates=exact_duplicates,
            conflicting_duplicates=conflicting_duplicates,
            missing_intervals=len(missing),
            out_of_order_records=out_of_order,
            invalid_timestamp_count=sum(
                item.error_code == "INVALID_TIMESTAMP" for item in rejected_source_records
            ),
            invalid_price_count=anomaly_counts.get(QualityAnomalyCode.INVALID_PRICE.value, 0),
            invalid_volume_count=anomaly_counts.get(QualityAnomalyCode.INVALID_VOLUME.value, 0),
            coverage_start_ns=min(timestamps, key=lambda item: item.value) if timestamps else None,
            coverage_end_ns=max(timestamps, key=lambda item: item.value) if timestamps else None,
            per_instrument_coverage=tuple(coverage),
            ruleset_version=self.policy.rules.version,
            acceptance_status=status,
            processing_timestamp_ns=detected_at,
            anomaly_counts=tuple(sorted(anomaly_counts.items())),
        )
        return QualityValidationResult(
            tuple(accepted),
            tuple(quarantined),
            tuple(rejected_source_records),
            tuple(anomalies),
            report,
        )

    @staticmethod
    def _same_observation(
        left: ParsedBarCandidate, right: ParsedBarCandidate
    ) -> bool:
        return (
            left.open,
            left.high,
            left.low,
            left.close,
            left.base_volume,
            left.quote_volume,
            left.trade_count,
            left.taker_buy_base_volume,
            left.taker_buy_quote_volume,
            left.close_time_ns,
            left.close_time_convention,
            left.timestamp_role,
            left.interval,
        ) == (
            right.open,
            right.high,
            right.low,
            right.close,
            right.base_volume,
            right.quote_volume,
            right.trade_count,
            right.taker_buy_base_volume,
            right.taker_buy_quote_volume,
            right.close_time_ns,
            right.close_time_convention,
            right.timestamp_role,
            right.interval,
        )

    @staticmethod
    def _count_out_of_order(
        candidates: tuple[ParsedBarCandidate, ...]
    ) -> int:
        last_by_source: dict[str, int] = {}
        count = 0
        for candidate in candidates:
            prior = last_by_source.get(candidate.source_file)
            if prior is not None and candidate.bar_start_ns.value < prior:
                count += 1
            last_by_source[candidate.source_file] = candidate.bar_start_ns.value
        return count

    @staticmethod
    def _make_anomaly(
        candidate: ParsedBarCandidate,
        code: QualityAnomalyCode,
        description: str,
        detected_at: TimestampNs,
        dataset_id: DatasetId | None,
        severity: AnomalySeverity,
        disposition: AnomalyDisposition,
    ) -> QualityAnomaly:
        anomaly_id = hashlib.sha256(
            f"{code.value}|{candidate.source_id}|{candidate.instrument_id}|{candidate.source_file}|{candidate.source_row_number}|{candidate.bar_start_ns.value}".encode()
        ).hexdigest()
        return QualityAnomaly(
            anomaly_id,
            code,
            severity,
            candidate.source_id,
            dataset_id,
            candidate.instrument_id,
            candidate.source_file,
            candidate.source_row_number,
            candidate.bar_start_ns,
            detected_at,
            description,
            f"{candidate.source_file}#{candidate.source_row_number}",
            disposition,
        )
