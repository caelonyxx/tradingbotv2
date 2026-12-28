"""Immutable source manifests for REST pages and downloaded archive revisions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.data.adapters.binance.archive import ArchivePeriod
from momentum_research_lab.domain.primitives import TimestampNs


class ChecksumStatus(StrEnum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True, slots=True)
class RawRestResponse:
    source_url: str
    request_parameters: tuple[tuple[str, str], ...]
    http_status: int
    retrieved_at_ns: TimestampNs
    response_sha256: str
    response_headers: tuple[tuple[str, str], ...]
    body: bytes

    def __post_init__(self) -> None:
        if self.http_status < 200 or self.http_status >= 300:
            raise ValueError("raw REST response must have a successful HTTP status")
        if len(self.response_sha256) != 64:
            raise ValueError("response_sha256 must be a SHA-256 digest")
        if not self.source_url:
            raise ValueError("source_url must be nonempty")


@dataclass(frozen=True, slots=True)
class ArchiveDownloadManifest:
    source_url: str
    symbol: str
    interval: str
    period: ArchivePeriod
    archive_date: str
    filename: str
    destination_path: str
    retrieved_at_ns: TimestampNs
    byte_size: int
    archive_sha256: str
    expected_sha256: str | None
    checksum_status: ChecksumStatus
    source_documentation_commit: str

    def __post_init__(self) -> None:
        if self.byte_size < 0:
            raise ValueError("byte_size must be nonnegative")
        if len(self.archive_sha256) != 64:
            raise ValueError("archive_sha256 must be a SHA-256 digest")
        if self.expected_sha256 is not None and len(self.expected_sha256) != 64:
            raise ValueError("expected_sha256 must be a SHA-256 digest")
        if self.checksum_status is ChecksumStatus.VERIFIED and self.expected_sha256 is None:
            raise ValueError("verified archive requires an expected checksum")
