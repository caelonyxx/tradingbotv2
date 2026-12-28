from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import pytest

from momentum_research_lab.data.ingestion.archive_reader import (
    ArchiveLimits,
    ArchiveReader,
    ArchiveValidationError,
)


def test_zip_reader_streams_multiple_csv_members_without_extraction(
    tmp_path: Path,
) -> None:
    path = tmp_path / "history.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("part-1.csv", "date,open\n2024-01-01,10\n")
        archive.writestr("nested/part-2.csv", "date,open\n2024-01-02,11\n")
    members = []
    for member, stream in ArchiveReader().iter_csv_members(path):
        members.append((member.name, stream.read()))
    assert members == [
        ("part-1.csv", "date,open\n2024-01-01,10\n"),
        ("nested/part-2.csv", "date,open\n2024-01-02,11\n"),
    ]
    assert sorted(item.name for item in tmp_path.iterdir()) == ["history.zip"]


def test_corrupt_zip_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "broken.zip"
    path.write_bytes(b"not a zip archive")
    with pytest.raises(ArchiveValidationError):
        list(ArchiveReader().iter_csv_members(path))


def test_zip_path_traversal_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "traversal.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("../outside.csv", "data")
    with pytest.raises(ArchiveValidationError, match="unsafe ZIP member"):
        list(ArchiveReader().iter_csv_members(path))


def test_oversized_zip_member_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "large.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("large.csv", "x" * 100)
    limits = ArchiveLimits(max_member_uncompressed_bytes=10)
    with pytest.raises(ArchiveValidationError, match="too large"):
        list(ArchiveReader(limits).iter_csv_members(path))


def test_excessive_compression_ratio_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "ratio.zip"
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("repetitive.csv", "0" * 10_000)
    limits = ArchiveLimits(max_compression_ratio=2.0)
    with pytest.raises(ArchiveValidationError, match="compression ratio"):
        list(ArchiveReader(limits).iter_csv_members(path))


def test_symlink_zip_member_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "symlink.zip"
    info = ZipInfo("link.csv")
    info.external_attr = (0o120777 << 16)
    with ZipFile(path, "w") as archive:
        archive.writestr(info, "target.csv")
    with pytest.raises(ArchiveValidationError, match="non-regular"):
        list(ArchiveReader().iter_csv_members(path))



def test_archive_member_count_and_total_size_limits_are_enforced(
    tmp_path: Path,
) -> None:
    path = tmp_path / "limits.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("one.csv", "12345")
        archive.writestr("two.csv", "67890")
    with pytest.raises(ArchiveValidationError, match="member limit"):
        list(
            ArchiveReader(ArchiveLimits(max_members=1)).iter_csv_members(path)
        )
    with pytest.raises(ArchiveValidationError, match="total uncompressed"):
        list(
            ArchiveReader(
                ArchiveLimits(max_total_uncompressed_bytes=5)
            ).iter_csv_members(path)
        )


def test_non_csv_archive_members_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "unexpected.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("notes.txt", "not market data")
    with pytest.raises(ArchiveValidationError, match="unsupported ZIP member"):
        list(ArchiveReader().iter_csv_members(path))



def test_corrupt_member_crc_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "bad-crc.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("data.csv", "payload")
    payload = bytearray(path.read_bytes())
    marker = payload.find(b"payload")
    assert marker >= 0
    payload[marker] ^= 1
    path.write_bytes(payload)
    with pytest.raises(ArchiveValidationError, match="CRC validation"):
        list(ArchiveReader().iter_csv_members(path))


def test_closing_archive_iterator_closes_member_stream(tmp_path: Path) -> None:
    path = tmp_path / "close.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("data.csv", "header\nvalue\n")
    iterator = ArchiveReader().iter_csv_members(path)
    _, stream = next(iterator)
    iterator.close()
    assert stream.closed
