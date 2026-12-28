from io import StringIO

import pytest

from momentum_research_lab.data.ingestion.csv_reader import (
    CSVReader,
    CSVSchemaError,
    _canonical_header,
)
from momentum_research_lab.data.ingestion.format_registry import (
    HEADER_ALIASES,
    build_default_registry,
    normalize_header,
)


def test_header_aliases_and_bom_are_normalized() -> None:
    profile = build_default_registry().get("headered_ohlcv_iso8601")
    stream = StringIO(
        " \ufeffDate,Open,High,Low,Close,Volume,Quote Volume,Number of Trades\n"
        "2024-01-01T00:00:00Z,10,12,9,11,100,1100,5\n"
    )
    rows = list(CSVReader().iter_rows(stream, profile))
    assert len(rows) == 1
    fields = dict(rows[0].fields)
    assert fields["timestamp"] == "2024-01-01T00:00:00Z"
    assert fields["base_volume"] == "100"
    assert fields["quote_volume"] == "1100"
    assert fields["trade_count"] == "5"


def test_header_normalization_handles_underscores_hyphens_and_spaces() -> None:
    profile = build_default_registry().get("headered_ohlcv_unix_ms")
    stream = StringIO(
        "open-time,Open,High,Low,Adj_Close,Base_Asset_Volume\n"
        "1704067200000,10,12,9,11,100\n"
    )
    rows = list(CSVReader().iter_rows(stream, profile))
    fields = dict(rows[0].fields)
    assert fields["timestamp"] == "1704067200000"
    assert fields["close"] == "11"
    assert fields["base_volume"] == "100"


def test_quote_volume_is_never_mapped_to_base_volume() -> None:
    profile = build_default_registry().get("headered_ohlcv_iso8601")
    stream = StringIO(
        "date,open,high,low,close,quote_volume\n"
        "2024-01-01T00:00:00Z,10,12,9,11,1100\n"
    )
    with pytest.raises(CSVSchemaError, match="base_volume"):
        list(CSVReader().iter_rows(stream, profile))


def test_duplicate_canonical_headers_are_rejected() -> None:
    profile = build_default_registry().get("headered_ohlcv_iso8601")
    stream = StringIO(
        "date,timestamp,open,high,low,close,volume\n"
        "2024-01-01T00:00:00Z,2024-01-01T00:00:00Z,10,12,9,11,100\n"
    )
    with pytest.raises(CSVSchemaError, match="multiple source columns"):
        list(CSVReader().iter_rows(stream, profile))


def test_row_field_count_mismatch_becomes_structured_row_error() -> None:
    profile = build_default_registry().get("headered_ohlcv_iso8601")
    stream = StringIO(
        "date,open,high,low,close,volume\n"
        "2024-01-01T00:00:00Z,10,12,9,11,100\n"
        "2024-01-02T00:00:00Z,10,12,9,11\n"
    )
    rows = list(CSVReader().iter_rows(stream, profile))
    assert rows[1].schema_error == "FIELD_COUNT_MISMATCH"
    assert rows[1].row_number == 3
    assert len(rows[1].raw_fields) == 5


def test_headerless_binance_profile_maps_all_twelve_columns() -> None:
    profile = build_default_registry().get("binance_spot_kline_us")
    stream = StringIO(
        "1704067200000000,10,12,9,11,100,1704153599999999,"
        "1100,5,40,440,0\n"
    )
    rows = list(CSVReader().iter_rows(stream, profile))
    fields = dict(rows[0].fields)
    assert fields["timestamp"] == "1704067200000000"
    assert fields["base_volume"] == "100"
    assert fields["quote_volume"] == "1100"
    assert fields["trade_count"] == "5"
    assert fields["taker_buy_base_volume"] == "40"
    assert fields["taker_buy_quote_volume"] == "440"
    assert rows[0].ignored_fields == (("ignore", "0"),)
    assert rows[0].raw_fields[0] == ("timestamp", "1704067200000000")


def test_headerless_binance_rejects_incorrect_field_count() -> None:
    profile = build_default_registry().get("binance_spot_kline_ms")
    rows = list(CSVReader().iter_rows(StringIO("1,2,3\n"), profile))
    assert rows[0].schema_error == "FIELD_COUNT_MISMATCH"



def test_every_declared_header_alias_maps_to_its_canonical_field() -> None:
    for canonical, aliases in HEADER_ALIASES.items():
        assert _canonical_header(normalize_header(canonical)) == canonical
        for alias in aliases:
            assert _canonical_header(normalize_header(alias)) == canonical


def test_incorrect_delimiter_is_not_guessed() -> None:
    profile = build_default_registry().get("headered_ohlcv_iso8601")
    stream = StringIO(
        "date;open;high;low;close;volume\n"
        "2024-01-01T00:00:00Z;10;12;9;11;100\n"
    )
    with pytest.raises(CSVSchemaError, match="missing required fields"):
        list(CSVReader().iter_rows(stream, profile))
