from dataclasses import replace
from decimal import Decimal

from momentum_research_lab.data.ingestion.records import (
    CloseTimeConvention,
    ParsedBarCandidate,
    RejectedSourceRecord,
    TimestampRole,
    TimestampUnit,
)
from momentum_research_lab.data.quality.acceptance import DataQualityEngine, QualityPolicy
from momentum_research_lab.data.quality.anomalies import QualityAnomalyCode
from momentum_research_lab.data.quality.reports import AcceptanceStatus
from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import FixedClock

DAY = 86_400_000_000_000
SOURCE = SourceId("binance-public")
VENUE = VenueId("binance-spot")
INSTRUMENT = InstrumentId("BTCUSDT")


def candidate(
    row: int,
    day: int,
    *,
    source: SourceId = SOURCE,
    source_file: str = "bars.csv",
    open_price: str = "10",
    high: str = "12",
    low: str = "9",
    close: str = "11",
    base_volume: str = "100",
    quote_volume: str = "1100",
    trade_count: int | None = 5,
    taker_base: str | None = "40",
) -> ParsedBarCandidate:
    return ParsedBarCandidate(
        source_id=source,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        source_file=source_file,
        source_file_hash="a" * 64,
        source_row_number=row,
        source_format="headered_ohlcv_unix_ms",
        original_timestamp=str(day * DAY // 1_000_000),
        original_timestamp_unit=TimestampUnit.UNIX_MILLISECONDS,
        timestamp_role=TimestampRole.BAR_OPEN,
        interval=MarketDataInterval.ONE_DAY,
        close_time_convention=CloseTimeConvention.UNSPECIFIED,
        bar_start_ns=TimestampNs(day * DAY),
        open=Decimal(open_price),
        high=Decimal(high),
        low=Decimal(low),
        close=Decimal(close),
        base_volume=Decimal(base_volume),
        quote_volume=Decimal(quote_volume) if quote_volume is not None else None,
        trade_count=trade_count,
        taker_buy_base_volume=Decimal(taker_base) if taker_base is not None else None,
    )


def engine(*, fail_on_gaps: bool = False) -> DataQualityEngine:
    return DataQualityEngine(
        clock=FixedClock(TimestampNs(999)),
        policy=QualityPolicy(fail_on_missing_intervals=fail_on_gaps),
    )


def test_valid_daily_candidate_is_accepted_without_mutation() -> None:
    item = candidate(2, 0)
    result = engine().validate([item])
    assert result.accepted_candidates == (item,)
    assert result.report.acceptance_status is AcceptanceStatus.ACCEPTED
    assert result.report.valid_rows == 1
    assert result.anomalies == ()


def test_invalid_price_is_quarantined_and_not_accepted() -> None:
    result = engine().validate([candidate(1, 0, open_price="0")])
    assert not result.accepted_candidates
    assert result.quarantined_candidates[0].anomaly_codes == (
        QualityAnomalyCode.INVALID_OHLC_RELATIONSHIP.value,
        QualityAnomalyCode.INVALID_PRICE.value,
    )
    assert result.report.acceptance_status is AcceptanceStatus.REJECTED


def test_invalid_ohlc_relationship_is_quarantined() -> None:
    result = engine().validate([candidate(1, 0, high="8")])
    assert not result.accepted_candidates
    assert QualityAnomalyCode.INVALID_OHLC_RELATIONSHIP in {
        item.anomaly_code for item in result.anomalies
    }


def test_negative_volume_and_trade_count_are_rejected() -> None:
    result = engine().validate([candidate(1, 0, base_volume="-1", trade_count=-2)])
    codes = {item.anomaly_code for item in result.anomalies}
    assert QualityAnomalyCode.INVALID_VOLUME in codes
    assert QualityAnomalyCode.INVALID_TRADE_COUNT in codes
    assert result.report.invalid_rows == 1


def test_taker_buy_volume_cannot_exceed_total_volume() -> None:
    result = engine().validate([candidate(1, 0, taker_base="101")])
    assert QualityAnomalyCode.INVALID_TAKER_BUY_VOLUME in {
        item.anomaly_code for item in result.anomalies
    }


def test_identical_duplicate_is_suppressed_and_provenance_remains_visible() -> None:
    first = candidate(1, 0, source_file="one.csv")
    second = candidate(1, 0, source=SourceId("second-source"), source_file="two.csv")
    result = engine().validate([first, second])
    assert result.accepted_candidates == (first,)
    assert result.report.exact_duplicates == 1
    assert result.report.acceptance_status is AcceptanceStatus.ACCEPTED_WITH_WARNINGS
    assert QualityAnomalyCode.DUPLICATE_IDENTICAL in {
        item.anomaly_code for item in result.anomalies
    }


def test_conflicting_duplicate_quarantines_every_member() -> None:
    first = candidate(1, 0, source_file="one.csv")
    second = candidate(1, 0, source=SourceId("second-source"), source_file="two.csv", close="12")
    result = engine().validate([first, second])
    assert not result.accepted_candidates
    assert len(result.quarantined_candidates) == 2
    assert result.report.conflicting_duplicates == 1
    assert result.report.acceptance_status is AcceptanceStatus.REJECTED


def test_daily_gap_is_reported_without_forward_filling() -> None:
    first, third = candidate(1, 0), candidate(2, 2)
    result = engine().validate([first, third])
    assert result.accepted_candidates == (first, third)
    assert result.report.missing_intervals == 1
    assert QualityAnomalyCode.MISSING_INTERVAL in {item.anomaly_code for item in result.anomalies}
    assert result.report.acceptance_status is AcceptanceStatus.ACCEPTED_WITH_WARNINGS


def test_policy_can_reject_documented_gaps() -> None:
    result = engine(fail_on_gaps=True).validate([candidate(1, 0), candidate(2, 2)])
    assert result.report.acceptance_status is AcceptanceStatus.REJECTED


def test_out_of_order_source_rows_are_flagged_but_sorted_output_is_deterministic() -> None:
    later = candidate(1, 1)
    earlier = candidate(2, 0)
    result = engine().validate([later, earlier])
    assert result.accepted_candidates == (earlier, later)
    assert result.report.out_of_order_records == 1
    assert QualityAnomalyCode.OUT_OF_ORDER_RECORD in {
        item.anomaly_code for item in result.anomalies
    }


def test_syntax_rejections_are_counted_and_preserved() -> None:
    rejected = RejectedSourceRecord(
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        source_file="bad.csv",
        source_file_hash="b" * 64,
        source_row_number=3,
        source_format="headered_ohlcv_iso8601",
        raw_values=(("date", "not-a-date"),),
        error_code="INVALID_TIMESTAMP",
        message="timestamp could not be parsed",
    )
    result = engine().validate([], rejected_source_records=(rejected,))
    assert result.rejected_source_records == (rejected,)
    assert result.report.invalid_timestamp_count == 1
    assert result.report.acceptance_status is AcceptanceStatus.REJECTED


def test_empty_dataset_is_incomplete_not_accepted() -> None:
    assert engine().validate([]).report.acceptance_status is AcceptanceStatus.INCOMPLETE


def test_expected_coverage_boundaries_are_inclusive_daily_bar_starts() -> None:
    result = engine().validate(
        [candidate(1, 1)],
        expected_start_ns=TimestampNs(0),
        expected_end_ns=TimestampNs(2 * DAY),
    )
    assert result.report.missing_intervals == 2



def test_inclusive_daily_close_time_uses_declared_millisecond_precision() -> None:
    item = replace(
        candidate(1, 0),
        close_time_ns=TimestampNs(DAY - 1_000_000),
        close_time_convention=CloseTimeConvention.INCLUSIVE,
        original_timestamp_unit=TimestampUnit.UNIX_MILLISECONDS,
    )
    result = engine().validate([item])
    assert result.accepted_candidates == (item,)


def test_inclusive_daily_close_time_uses_declared_microsecond_precision() -> None:
    item = replace(
        candidate(1, 0),
        close_time_ns=TimestampNs(DAY - 1_000),
        close_time_convention=CloseTimeConvention.INCLUSIVE,
        original_timestamp_unit=TimestampUnit.UNIX_MICROSECONDS,
    )
    result = engine().validate([item])
    assert result.accepted_candidates == (item,)


def test_inclusive_daily_close_time_rejects_precision_mismatch() -> None:
    item = replace(
        candidate(1, 0),
        close_time_ns=TimestampNs(DAY - 1),
        close_time_convention=CloseTimeConvention.INCLUSIVE,
        original_timestamp_unit=TimestampUnit.UNIX_MICROSECONDS,
    )
    result = engine().validate([item])
    assert QualityAnomalyCode.INVALID_CLOSE_TIME in {
        anomaly.anomaly_code for anomaly in result.anomalies
    }
