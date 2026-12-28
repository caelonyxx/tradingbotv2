from pathlib import Path

import pytest

from momentum_research_lab.infrastructure.filesystem import atomic_write_bytes, atomic_write_text


def test_atomic_write_bytes_replaces_destination(tmp_path: Path) -> None:
    destination = tmp_path / "result.bin"
    destination.write_bytes(b"old")
    atomic_write_bytes(destination, b"new")
    assert destination.read_bytes() == b"new"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["result.bin"]


def test_atomic_write_text_uses_explicit_encoding(tmp_path: Path) -> None:
    destination = tmp_path / "result.txt"
    atomic_write_text(destination, "café")
    assert destination.read_bytes() == "café".encode()


def test_atomic_write_does_not_create_parent(tmp_path: Path) -> None:
    destination = tmp_path / "missing" / "result.txt"
    with pytest.raises(FileNotFoundError):
        atomic_write_text(destination, "data")
    assert not destination.parent.exists()


def test_atomic_write_rejects_wrong_payload_type(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        atomic_write_bytes(tmp_path / "result.bin", "not bytes")  # type: ignore[arg-type]
