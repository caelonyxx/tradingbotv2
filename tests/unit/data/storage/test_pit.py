from momentum_research_lab.data.storage.pit import PITCandidate, PointInTimeSelector
from momentum_research_lab.data.storage.revisions import RevisionInputs, create_revision_id
from momentum_research_lab.domain.identifiers import InstrumentId, SourceId
from momentum_research_lab.domain.primitives import TimestampNs

INSTRUMENT = InstrumentId("BINANCE:BTCUSDT")
SOURCE = SourceId("binance-spot")


def candidate(
    record: str,
    *,
    knowledge: int | None,
    ingested: int = 10,
    revision: int = 1,
    retracted: bool = False,
    valid_from: int = 100,
) -> PITCandidate[str]:
    return PITCandidate(
        record=record,
        instrument_id=INSTRUMENT,
        source_id=SOURCE,
        valid_from_ns=TimestampNs(valid_from),
        valid_to_ns=None,
        knowledge_ts_ns=TimestampNs(knowledge) if knowledge is not None else None,
        as_of_ingest_ns=TimestampNs(ingested),
        revision_seq=revision,
        retracted=retracted,
    )


def test_pit_filters_both_time_domains_before_revision_selection() -> None:
    result = PointInTimeSelector.select(
        (
            candidate("visible", knowledge=90, revision=1),
            candidate("future-knowledge", knowledge=101, revision=99),
            candidate("after-snapshot", knowledge=80, ingested=21, revision=100),
            candidate("not-yet-valid", knowledge=80, valid_from=101, revision=101),
        ),
        decision_ts_ns=TimestampNs(100),
        snapshot_cutoff_ns=TimestampNs(20),
    )
    assert result.records == ("visible",)
    assert result.excluded_future_knowledge == 1
    assert result.excluded_after_snapshot == 1


def test_pit_chooses_latest_eligible_revision_and_tie_breaks_by_sequence() -> None:
    result = PointInTimeSelector.select(
        (
            candidate("old", knowledge=80, revision=1),
            candidate("new-low-seq", knowledge=90, revision=2),
            candidate("new-high-seq", knowledge=90, revision=3),
        ),
        decision_ts_ns=TimestampNs(100),
        snapshot_cutoff_ns=TimestampNs(20),
    )
    assert result.records == ("new-high-seq",)


def test_pit_excludes_unknown_and_retracted_records() -> None:
    result = PointInTimeSelector.select(
        (
            candidate("unknown", knowledge=None),
            candidate("retracted", knowledge=80, retracted=True),
        ),
        decision_ts_ns=TimestampNs(100),
        snapshot_cutoff_ns=TimestampNs(20),
    )
    assert result.records == ()
    assert result.excluded_unknown_availability == 1


def test_revision_identity_covers_all_transformation_inputs() -> None:
    base = RevisionInputs(
        source_hashes=("a" * 64,),
        parser_version="1",
        validator_version="1",
        adapter_version="1",
        normalization_config_hash="b" * 64,
        storage_schema_version=1,
    )
    changed = RevisionInputs(
        source_hashes=("a" * 64,),
        parser_version="2",
        validator_version="1",
        adapter_version="1",
        normalization_config_hash="b" * 64,
        storage_schema_version=1,
    )
    assert create_revision_id(base) == create_revision_id(base)
    assert create_revision_id(base) != create_revision_id(changed)
