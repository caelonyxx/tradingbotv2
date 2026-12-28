"""Immutable source manifests for downloaded Binance archive revisions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.data.adapters.binance.archive import ArchivePeriod
from momentum_research_lab.domain.primitives import TimestampNs


class ChecksumStatus(StrEnum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True, slots=True)
class ArchiveDownloadManifest:
    source_url: str
    symbol: str
    interval: str
    period: ArchivePeriod
    archive_date: str
    filename: str
    ingestion_profile_name: str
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
        if self.ingestion_profile_name not in {
            "binance_spot_kline_ms",
            "binance_spot_kline_us",
        }:
            raise ValueError("unknown Binance Spot archive ingestion profile")
