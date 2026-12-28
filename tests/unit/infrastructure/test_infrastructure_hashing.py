import hashlib
from pathlib import Path

from momentum_research_lab.infrastructure.hashing import (
    sha256_bytes,
    sha256_canonical,
    sha256_file,
    sha256_metadata,
)


def test_sha256_bytes_matches_standard_digest() -> None:
    assert sha256_bytes(b"mrl") == hashlib.sha256(b"mrl").hexdigest()


def test_sha256_file_streams_content(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"abcdefgh")
    assert sha256_file(path, chunk_size=2) == hashlib.sha256(b"abcdefgh").hexdigest()


def test_canonical_hash_ignores_mapping_insertion_order() -> None:
    assert sha256_canonical({"b": 2, "a": 1}) == sha256_canonical({"a": 1, "b": 2})
    assert sha256_metadata({"version": "1"}) == sha256_canonical({"version": "1"})
