"""Defensive ZIP inspection and direct streaming of supported CSV members."""

from __future__ import annotations

import io
import math
import stat
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from pathlib import PurePosixPath, PureWindowsPath
from typing import TextIO


class ArchiveValidationError(ValueError):
    """ZIP archive rejection with a stable machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ArchiveLimits:
    max_members: int = 1_000
    max_member_uncompressed_bytes: int = 512 * 1024 * 1024
    max_total_uncompressed_bytes: int = 2 * 1024 * 1024 * 1024
    max_compression_ratio: float = 100.0

    def __post_init__(self) -> None:
        if min(
            self.max_members,
            self.max_member_uncompressed_bytes,
            self.max_total_uncompressed_bytes,
        ) <= 0:
            raise ValueError("archive size limits must be positive")
        if not math.isfinite(self.max_compression_ratio) or (
            self.max_compression_ratio < 1
        ):
            raise ValueError("max_compression_ratio must be finite and at least one")


@dataclass(frozen=True, slots=True)
class ArchiveMember:
    name: str
    uncompressed_bytes: int
    compressed_bytes: int
    crc32: int


class ArchiveReader:
    """Validate archive metadata before streaming CSV members without extraction."""

    def __init__(self, limits: ArchiveLimits | None = None) -> None:
        self.limits = limits or ArchiveLimits()

    def iter_csv_members(
        self, path: str | Path, *, encoding: str = "utf-8-sig"
    ) -> Iterator[tuple[ArchiveMember, TextIO]]:
        archive_path = Path(path)
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                infos = archive.infolist()
                members = self._validate_infos(infos)
                corrupt_member = archive.testzip()
                if corrupt_member is not None:
                    raise ArchiveValidationError(
                        "CORRUPT_ZIP_MEMBER",
                        f"ZIP CRC validation failed for {corrupt_member}",
                    )
                for info in members:
                    with archive.open(info, "r") as binary_stream:
                        with io.TextIOWrapper(
                            binary_stream, encoding=encoding, newline=""
                        ) as text_stream:
                            yield (
                                ArchiveMember(
                                    info.filename,
                                    info.file_size,
                                    info.compress_size,
                                    info.CRC,
                                ),
                                text_stream,
                            )
        except ArchiveValidationError:
            raise
        except (
            OSError,
            zipfile.BadZipFile,
            zipfile.LargeZipFile,
            RuntimeError,
            zlib.error,
        ) as exc:
            raise ArchiveValidationError(
                "INVALID_ARCHIVE", f"unable to read ZIP archive: {exc}"
            ) from exc

    def _validate_infos(
        self, infos: list[zipfile.ZipInfo]
    ) -> tuple[zipfile.ZipInfo, ...]:
        if not infos:
            raise ArchiveValidationError("EMPTY_ARCHIVE", "ZIP archive is empty")
        if len(infos) > self.limits.max_members:
            raise ArchiveValidationError(
                "TOO_MANY_MEMBERS", "ZIP archive exceeds the configured member limit"
            )
        total_size = 0
        csv_members: list[zipfile.ZipInfo] = []
        for info in infos:
            self._validate_member_path(info.filename)
            if info.is_dir():
                raise ArchiveValidationError(
                    "UNEXPECTED_ARCHIVE_ENTRY", "directory entries are not supported"
                )
            mode = info.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (file_type not in (0, stat.S_IFREG)):
                raise ArchiveValidationError(
                    "UNEXPECTED_ARCHIVE_ENTRY", "non-regular ZIP entries are not supported"
                )
            if not info.filename.lower().endswith(".csv"):
                raise ArchiveValidationError(
                    "UNEXPECTED_ARCHIVE_ENTRY",
                    f"unsupported ZIP member type: {info.filename}",
                )
            if info.file_size > self.limits.max_member_uncompressed_bytes:
                raise ArchiveValidationError(
                    "MEMBER_TOO_LARGE", f"ZIP member is too large: {info.filename}"
                )
            total_size += info.file_size
            if total_size > self.limits.max_total_uncompressed_bytes:
                raise ArchiveValidationError(
                    "ARCHIVE_TOO_LARGE", "ZIP archive exceeds total uncompressed limit"
                )
            ratio = (
                math.inf
                if info.file_size > 0 and info.compress_size == 0
                else info.file_size / max(info.compress_size, 1)
            )
            if ratio > self.limits.max_compression_ratio:
                raise ArchiveValidationError(
                    "COMPRESSION_RATIO_EXCEEDED",
                    f"ZIP member compression ratio is too high: {info.filename}",
                )
            csv_members.append(info)
        if not csv_members:
            raise ArchiveValidationError(
                "NO_SUPPORTED_MEMBERS", "ZIP archive contains no supported CSV members"
            )
        return tuple(csv_members)

    @staticmethod
    def _validate_member_path(name: str) -> None:
        posix_path = PurePosixPath(name)
        windows_path = PureWindowsPath(name)
        if (
            not name
            or "\\" in name
            or posix_path.is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or ".." in posix_path.parts
        ):
            raise ArchiveValidationError(
                "PATH_TRAVERSAL", f"unsafe ZIP member path: {name!r}"
            )
