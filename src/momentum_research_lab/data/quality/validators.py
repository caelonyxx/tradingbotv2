"""Record-level semantic validation for parsed market-data candidates."""

from __future__ import annotations

import hashlib

from momentum_research_lab.data.ingestion.records import (
    CloseTimeConvention,
    ParsedBarCandidate,
    TimestampUnit,
)
from momentum_research_lab.data.quality.anomalies import (
    AnomalyDisposition,
    AnomalySeverity,
    QualityAnomaly,
    QualityAnomalyCode,
)
from momentum_research_lab.data.quality.rules import QualityRuleSet
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import DatasetId
from momentum_research_lab.domain.primitives import TimestampNs

_NS_PER_DAY = 86_400_000_000_000


def _anomaly(
    candidate: ParsedBarCandidate,
    code: QualityAnomalyCode,
    description: str,
    detected_at: TimestampNs,
    dataset_id: DatasetId | None,
) -> QualityAnomaly:
    identity = "|".join(
        (
            code.value,
            str(candidate.source_id),
            str(candidate.instrument_id),
            candidate.source_file,
            str(candidate.source_row_number),
            str(candidate.bar_start_ns.value),
            description,
        )
    )
    anomaly_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return QualityAnomaly(
        anomaly_id=anomaly_id,
        anomaly_code=code,
        severity=AnomalySeverity.ERROR,
        source_id=candidate.source_id,
        dataset_id=dataset_id,
        instrument_id=candidate.instrument_id,
        source_file=candidate.source_file,
        source_row=candidate.source_row_number,
        affected_timestamp_ns=candidate.bar_start_ns,
        detection_timestamp_ns=detected_at,
        description=description,
        raw_value_reference=f"{candidate.source_file}#{candidate.source_row_number}",
        disposition=AnomalyDisposition.QUARANTINED,
    )


def validate_candidate(
    candidate: ParsedBarCandidate,
    *,
    detected_at: TimestampNs,
    rules: QualityRuleSet,
    dataset_id: DatasetId | None = None,
) -> tuple[QualityAnomaly, ...]:
    """Return every semantic anomaly; never mutate or silently repair a candidate."""
    anomalies: list[QualityAnomaly] = []
    prices = (candidate.open, candidate.high, candidate.low, candidate.close)
    if any(not value.is_finite() or value <= 0 for value in prices):
        anomalies.append(
            _anomaly(
                candidate,
                QualityAnomalyCode.INVALID_PRICE,
                "OHLC prices must all be finite and strictly positive.",
                detected_at,
                dataset_id,
            )
        )

    if (
        candidate.high < candidate.low
        or candidate.high < max(candidate.open, candidate.close)
        or candidate.low > min(candidate.open, candidate.close)
    ):
        anomalies.append(
            _anomaly(
                candidate,
                QualityAnomalyCode.INVALID_OHLC_RELATIONSHIP,
                "OHLC values violate high/low containment invariants.",
                detected_at,
                dataset_id,
            )
        )

    volumes = (candidate.base_volume, candidate.quote_volume)
    if any(value is not None and (not value.is_finite() or value < 0) for value in volumes):
        anomalies.append(
            _anomaly(
                candidate,
                QualityAnomalyCode.INVALID_VOLUME,
                "Base and quote volumes must be finite and nonnegative.",
                detected_at,
                dataset_id,
            )
        )

    if (
        rules.require_nonnegative_trade_count
        and candidate.trade_count is not None
        and candidate.trade_count < 0
    ):
        anomalies.append(
            _anomaly(
                candidate,
                QualityAnomalyCode.INVALID_TRADE_COUNT,
                "Trade count must be a nonnegative integer.",
                detected_at,
                dataset_id,
            )
        )

    if rules.validate_taker_buy_bounds:
        taker_values = (
            (candidate.taker_buy_base_volume, candidate.base_volume),
            (candidate.taker_buy_quote_volume, candidate.quote_volume),
        )
        invalid_taker = any(
            taker is not None
            and (not taker.is_finite() or taker < 0 or (total is not None and taker > total))
            for taker, total in taker_values
        )
        if invalid_taker:
            anomalies.append(
                _anomaly(
                    candidate,
                    QualityAnomalyCode.INVALID_TAKER_BUY_VOLUME,
                    "Taker-buy volume must be finite, nonnegative and no greater "
                    "than total volume.",
                    detected_at,
                    dataset_id,
                )
            )

    if (
        rules.require_daily_utc_alignment
        and candidate.interval is MarketDataInterval.ONE_DAY
        and candidate.bar_start_ns.value % _NS_PER_DAY != 0
    ):
        anomalies.append(
            _anomaly(
                candidate,
                QualityAnomalyCode.BAR_ALIGNMENT_ERROR,
                "Daily bar start must align to 00:00:00 UTC.",
                detected_at,
                dataset_id,
            )
        )

    if candidate.close_time_ns is not None:
        if candidate.close_time_ns.value < candidate.bar_start_ns.value:
            anomalies.append(
                _anomaly(
                    candidate,
                    QualityAnomalyCode.INVALID_CLOSE_TIME,
                    "Close time precedes the bar open time.",
                    detected_at,
                    dataset_id,
                )
            )
        elif candidate.interval is MarketDataInterval.ONE_DAY:
            expected_end = candidate.bar_start_ns.value + _NS_PER_DAY
            if candidate.close_time_convention is CloseTimeConvention.INCLUSIVE:
                unit_ns = {
                    TimestampUnit.UNIX_SECONDS: 1_000_000_000,
                    TimestampUnit.UNIX_MILLISECONDS: 1_000_000,
                    TimestampUnit.UNIX_MICROSECONDS: 1_000,
                    TimestampUnit.UNIX_NANOSECONDS: 1,
                    TimestampUnit.ISO8601: 1,
                }[candidate.original_timestamp_unit]
                valid_close = candidate.close_time_ns.value == expected_end - unit_ns
            elif candidate.close_time_convention is CloseTimeConvention.EXCLUSIVE:
                valid_close = candidate.close_time_ns.value == expected_end
            else:
                valid_close = True
            if not valid_close:
                anomalies.append(
                    _anomaly(
                        candidate,
                        QualityAnomalyCode.INVALID_CLOSE_TIME,
                        "Daily close time conflicts with its declared endpoint convention.",
                        detected_at,
                        dataset_id,
                    )
                )

    return tuple(anomalies)
