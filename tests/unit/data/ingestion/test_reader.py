from decimal import Decimal
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

import momentum_research_lab.data.ingestion.reader as reader_module
from momentum_research_lab.data.ingestion.reader import (
    HistoricalFileReader,
    IngestionFileError,
)
from momentum_research_lab.data.ingestion.records import ParsingStatus
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId, VenueId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import FixedClock
from momentum_research_lab.infrastructure.hashing import sha256_file

SOURCE = SourceId("binance-public")
VENUE = VenueId("binance-spot")
INSTRUMENT = InstrumentId("BTCUSDT")
HEADER = "date,open,high,low,close,volume,quote volume,trades\n"


def _reader(batch_size: int = 10_000) -> HistoricalFileReader:
    return HistoricalFileReader(
        batch_size=batch_size,
        clock=FixedClock(TimestampNs(100)),
    )


def test_streaming_batches_and_ingestion_summary_are_deterministic(
    tmp_path: Path,
) -> None:
    path = tmp_path / "bars.csv"
    path.write_text(
        HEADER
        + "2024-01-01T00:00:00Z,10,12,9,11,100,1100,5\n"
        + "2024-01-02T00:00:00Z,11,13,10,12,101,1212,6\n"
        + "2024-01-03T00:00:00Z,12,14,11,13,102,1326,7\n",
        encoding="utf-8",
    )
    batches = []
    result = _reader(batch_size=2).ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert [batch.rows_read for batch in batches] == [2, 1]
    assert result.rows_read == 3
    assert result.rows_parsed == 3
    assert result.rows_accepted_for_validation == 3
    assert result.rows_rejected == 0
    assert result.source_file_hashes == (sha256_file(path),)
    assert batches[0].candidates[0].parsing_status is ParsingStatus.PARSED_CANDIDATE
    assert batches[0].candidates[0].base_volume == Decimal("100")
    assert batches[0].candidates[0].quote_volume == Decimal("1100")
    assert result.processing_started_at_ns == TimestampNs(100)
    assert result.processing_completed_at_ns == TimestampNs(100)

    repeated = _reader(batch_size=2).ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
    )
    assert repeated == result


def test_parse_failure_is_preserved_as_rejection(tmp_path: Path) -> None:
    path = tmp_path / "bad-row.csv"
    path.write_text(
        HEADER
        + "not-a-date,10,12,9,11,100,1100,5\n"
        + "2024-01-02T00:00:00Z,11,13,10,12,101,1212,6\n",
        encoding="utf-8",
    )
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert result.rows_read == 2
    assert result.rows_parsed == 1
    assert result.rows_rejected == 1
    assert result.parsing_error_counts == (("INVALID_TIMESTAMP", 1),)
    assert batches[0].rejected[0].parsing_status is ParsingStatus.REJECTED
    assert batches[0].rejected[0].raw_values[0][1] == "not-a-date"


def test_duplicate_source_rows_are_preserved_for_quality_engine(
    tmp_path: Path,
) -> None:
    path = tmp_path / "duplicates.csv"
    row = "2024-01-01T00:00:00Z,10,12,9,11,100,1100,5\n"
    path.write_text(HEADER + row + row, encoding="utf-8")
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert result.rows_parsed == 2
    assert result.duplicate_candidates == 0
    assert len(batches[0].candidates) == 2
    assert batches[0].candidates[0].bar_start_ns == batches[0].candidates[1].bar_start_ns


def test_binance_microsecond_profile_preserves_extended_kline_fields(
    tmp_path: Path,
) -> None:
    path = tmp_path / "binance.csv"
    path.write_text(
        "1704067200000000,10,12,9,11,100,1704153599999999,1100,5,40,440,0\n",
        encoding="utf-8",
    )
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="binance_spot_kline_us",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    candidate = batches[0].candidates[0]
    assert candidate.bar_start_ns.value == 1_704_067_200_000_000_000
    assert candidate.quote_volume == Decimal("1100")
    assert candidate.trade_count == 5
    assert candidate.taker_buy_base_volume == Decimal("40")
    assert candidate.taker_buy_quote_volume == Decimal("440")
    assert candidate.ignored_fields == (("ignore", "0"),)
    assert result.rows_parsed == 1


def test_zip_archive_with_multiple_csv_members_is_ingested(tmp_path: Path) -> None:
    path = tmp_path / "bars.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            "one.csv",
            HEADER + "2024-01-01T00:00:00Z,10,12,9,11,100,1100,5\n",
        )
        archive.writestr(
            "two.csv",
            HEADER + "2024-01-02T00:00:00Z,11,13,10,12,101,1212,6\n",
        )
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert result.rows_parsed == 2
    assert {item.source_file.split("!")[-1] for item in batches[0].candidates} == {
        "one.csv",
        "two.csv",
    }


def test_invalid_numeric_row_is_quarantined_not_silently_repaired(
    tmp_path: Path,
) -> None:
    path = tmp_path / "invalid-number.csv"
    path.write_text(
        HEADER + "2024-01-01T00:00:00Z,NaN,12,9,11,100,1100,5\n",
        encoding="utf-8",
    )
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert result.rows_parsed == 0
    assert result.rows_rejected == 1
    assert result.parsing_error_counts == (("NON_FINITE_NUMERIC", 1),)
    assert batches[0].rejected[0].raw_values[1][1] == "NaN"



def test_source_file_change_during_ingestion_is_detected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mutable.csv"
    path.write_text(
        HEADER + "2024-01-01T00:00:00Z,10,12,9,11,100,1100,5\n",
        encoding="utf-8",
    )
    digests = iter(("a" * 64, "b" * 64))
    monkeypatch.setattr(reader_module, "sha256_file", lambda _: next(digests))
    reader = _reader()
    with pytest.raises(IngestionFileError, match="changed while"):
        list(
            reader.iter_batches(
                path,
                profile_name="headered_ohlcv_iso8601",
                source_id=SOURCE,
                venue_id=VENUE,
                instrument_id=INSTRUMENT,
            )
        )



def test_negative_trade_count_is_parsed_for_quality_validation(
    tmp_path: Path,
) -> None:
    path = tmp_path / "negative-trades.csv"
    path.write_text(
        HEADER + "2024-01-01T00:00:00Z,10,12,9,11,100,1100,-1\n",
        encoding="utf-8",
    )
    batches = []
    result = _reader().ingest_file(
        path,
        profile_name="headered_ohlcv_iso8601",
        source_id=SOURCE,
        venue_id=VENUE,
        instrument_id=INSTRUMENT,
        on_batch=batches.append,
    )
    assert result.rows_parsed == 1
    assert batches[0].candidates[0].trade_count == -1
