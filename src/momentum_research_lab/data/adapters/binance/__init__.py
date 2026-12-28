"""Read-only Binance Spot historical market-data adapter."""

from momentum_research_lab.data.adapters.binance.archive import (
    ArchiveLocator,
    ArchivePeriod,
    ArchiveRequest,
    build_archive_locators,
)
from momentum_research_lab.data.adapters.binance.downloader import (
    ArchiveDownloadResult,
    ArchiveDownloader,
    ArchiveChecksumMismatch,
)
from momentum_research_lab.data.adapters.binance.exchange_info import (
    ExchangeInfoClient,
    InstrumentMetadataSnapshot,
)
from momentum_research_lab.data.adapters.binance.rest import (
    BinanceHTTPError,
    BinanceRestClient,
    BinanceSpotRestAdapter,
    HttpResponse,
    HttpTransport,
    UrllibTransport,
)

__all__ = [
    "ArchiveChecksumMismatch",
    "ArchiveDownloadResult",
    "ArchiveDownloader",
    "ArchiveLocator",
    "ArchivePeriod",
    "ArchiveRequest",
    "BinanceHTTPError",
    "BinanceRestClient",
    "BinanceSpotRestAdapter",
    "ExchangeInfoClient",
    "HttpResponse",
    "HttpTransport",
    "InstrumentMetadataSnapshot",
    "UrllibTransport",
    "build_archive_locators",
]
