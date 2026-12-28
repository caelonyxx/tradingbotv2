from pathlib import Path

import pytest

from momentum_research_lab.data.storage.paths import StorageLayout
from momentum_research_lab.data.storage.raw_store import RawStore
from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.primitives import TimestampNs


def test_raw_store_is_content_addressed_and_verifies_reads(tmp_path: Path) -> None:
    layout = StorageLayout(tmp_path).ensure()
    store = RawStore(layout)
    reference = store.put_bytes(
        b"immutable-source",
        source_id=SourceId("binance-spot"),
        acquired_at_ns=TimestampNs(100),
        retrieval_method="fixture",
        checksum_status="VERIFIED",
    )
    assert store.read_bytes(reference) == b"immutable-source"
    assert (
        store.put_bytes(
            b"immutable-source",
            source_id=SourceId("binance-spot"),
            acquired_at_ns=TimestampNs(100),
            retrieval_method="fixture",
            checksum_status="VERIFIED",
        )
        == reference
    )
    layout.resolve(reference.relative_path).write_bytes(b"tampered")
    with pytest.raises(ValueError, match="byte size|SHA-256"):
        store.read_bytes(reference)
