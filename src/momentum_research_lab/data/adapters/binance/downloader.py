"""Bounded, checksum-aware and revision-preserving Binance Spot archive downloader."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

from momentum_research_lab.data.adapters.binance.archive import (
    ArchiveLocator,
    ArchiveRequest,
    build_archive_locators,
)
from momentum_research_lab.data.adapters.binance.rest import BinanceRestClient
from momentum_research_lab.data.adapters.binance.source_manifest import (
    ArchiveDownloadManifest,
    ChecksumStatus,
)
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import Clock, SystemClock
from momentum_research_lab.infrastructure.hashing import sha256_bytes, sha256_file

PUBLIC_DATA_REPO_COMMIT = "65789b9bdaf74e065f9db6540296b148be0eac0a"
_CHECKSUM_LINE = re.compile(r"^\s*([0-9a-fA-F]{64})(?:\s+\*?(.+?))?\s*$")


class ArchiveChecksumMismatch(RuntimeError):
    """Downloaded ZIP bytes do not match the provider's published checksum."""


class ArchiveDownloadError(RuntimeError):
    """Archive download could not be completed safely."""


@dataclass(frozen=True, slots=True)
class ArchiveDownloadResult:
    manifests: tuple[ArchiveDownloadManifest, ...]
    missing_archive_urls: tuple[str, ...]
    downloaded_bytes: int


class ArchiveDownloader:
    """Download explicit archive ranges; never overwrite an existing revision."""

    def __init__(
        self,
        client: BinanceRestClient | None = None,
        *,
        clock: Clock | None = None,
        max_download_bytes: int = 256 * 1024 * 1024,
    ) -> None:
        if max_download_bytes < 1:
            raise ValueError("max_download_bytes must be positive")
        self.client = client or BinanceRestClient(base_url="https://data.binance.vision")
        self.clock = clock or SystemClock()
        self.max_download_bytes = max_download_bytes

    def download(
        self,
        request: ArchiveRequest,
        *,
        destination_root: str | Path,
    ) -> ArchiveDownloadResult:
        root = Path(destination_root).expanduser().resolve()
        manifests: list[ArchiveDownloadManifest] = []
        missing: list[str] = []
        total_bytes = 0
        for locator in build_archive_locators(request):
            response = self.client.get(
                locator.url,
                max_response_bytes=self.max_download_bytes,
                allow_statuses=frozenset({404}),
                request_weight=0,
            )
            if response.status_code == 404:
                missing.append(locator.url)
                continue
            archive_bytes = response.body
            if len(archive_bytes) > self.max_download_bytes:
                raise ArchiveDownloadError("archive exceeded configured download size limit")

            checksum_response = self.client.get(
                locator.checksum_url,
                max_response_bytes=16 * 1024,
                allow_statuses=frozenset({404}),
                request_weight=0,
            )
            expected_hash: str | None
            if checksum_response.status_code == 404:
                expected_hash = None
                checksum_status = ChecksumStatus.UNVERIFIED
            else:
                expected_hash = self._parse_checksum(
                    checksum_response.body,
                    expected_filename=locator.filename,
                )
                checksum_status = ChecksumStatus.VERIFIED

            actual_hash = sha256_bytes(archive_bytes)
            if expected_hash is not None and actual_hash != expected_hash:
                raise ArchiveChecksumMismatch(
                    f"SHA-256 mismatch for {locator.filename}; archive was not stored"
                )

            destination = self._destination(root, locator)
            destination = self._revision_path_if_needed(destination, actual_hash)
            self._atomic_write(destination, archive_bytes, root)
            retrieved_at = self.clock.now_ns()
            manifests.append(
                ArchiveDownloadManifest(
                    source_url=locator.url,
                    symbol=locator.symbol,
                    interval=locator.interval,
                    period=locator.period,
                    archive_date=locator.archive_date.isoformat(),
                    filename=locator.filename,
                    ingestion_profile_name=locator.ingestion_profile_name,
                    destination_path=str(destination),
                    retrieved_at_ns=retrieved_at,
                    byte_size=len(archive_bytes),
                    archive_sha256=actual_hash,
                    expected_sha256=expected_hash,
                    checksum_status=checksum_status,
                    source_documentation_commit=PUBLIC_DATA_REPO_COMMIT,
                )
            )
            total_bytes += len(archive_bytes)
        return ArchiveDownloadResult(tuple(manifests), tuple(missing), total_bytes)

    @staticmethod
    def _parse_checksum(body: bytes, *, expected_filename: str) -> str:
        try:
            text = body.decode("ascii").strip()
        except UnicodeDecodeError as exc:
            raise ArchiveDownloadError("checksum file must be ASCII") from exc
        match = _CHECKSUM_LINE.fullmatch(text)
        if match is None:
            raise ArchiveDownloadError("checksum file did not match the documented sha256sum format")
        named_file = match.group(2)
        if named_file is not None and Path(named_file.strip()).name != expected_filename:
            raise ArchiveDownloadError("checksum file names a different archive")
        return match.group(1).lower()

    @staticmethod
    def _destination(root: Path, locator: ArchiveLocator) -> Path:
        return (
            root
            / "spot"
            / locator.period.value
            / "klines"
            / locator.symbol
            / locator.interval
            / locator.filename
        )

    @staticmethod
    def _revision_path_if_needed(destination: Path, digest: str) -> Path:
        if destination.is_symlink():
            raise ArchiveDownloadError("refusing to follow an existing archive symlink")
        if not destination.exists():
            return destination
        if sha256_file(destination) == digest:
            return destination
        return destination.parent / "revisions" / digest / destination.name

    @staticmethod
    def _atomic_write(destination: Path, content: bytes, root: Path) -> None:
        parent = destination.parent.resolve()
        if not parent.is_relative_to(root):
            raise ArchiveDownloadError("archive destination escaped configured storage root")
        parent.mkdir(parents=True, exist_ok=True)
        if destination.is_symlink():
            raise ArchiveDownloadError("refusing to overwrite an archive symlink")
        if destination.exists():
            if sha256_file(destination) == sha256_bytes(content):
                return
            raise ArchiveDownloadError("refusing to overwrite an existing archive revision")
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=parent,
                prefix=".download-",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_path = stream.name
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_path, destination)
        except OSError as exc:
            raise ArchiveDownloadError("atomic archive write failed") from exc
        finally:
            if temporary_path is not None and os.path.exists(temporary_path):
                os.unlink(temporary_path)
