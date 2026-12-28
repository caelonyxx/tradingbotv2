"""Official Binance Spot public archive locators and date-range enumeration."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from urllib.parse import quote, urlsplit

from momentum_research_lab.domain.enums import MarketDataInterval


class ArchivePeriod(StrEnum):
    DAILY = "daily"
    MONTHLY = "monthly"


@dataclass(frozen=True, slots=True)
class ArchiveRequest:
    symbol: str
    interval: str
    start_date: date
    end_date: date
    period: ArchivePeriod = ArchivePeriod.DAILY

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z0-9]{3,20}", self.symbol):
            raise ValueError("symbol must be an explicit uppercase exchange symbol")
        if self.interval != MarketDataInterval.ONE_DAY.value:
            raise ValueError("initial adapter archive profile supports only 1d")
        if self.end_date < self.start_date:
            raise ValueError("end_date must not precede start_date")
        if not isinstance(self.period, ArchivePeriod):
            raise ValueError("period must be an ArchivePeriod")


@dataclass(frozen=True, slots=True)
class ArchiveLocator:
    symbol: str
    interval: str
    period: ArchivePeriod
    archive_date: date
    filename: str
    url: str
    checksum_url: str

    @property
    def ingestion_profile_name(self) -> str:
        """Select the explicit Spot archive timestamp profile by archive date."""
        if self.archive_date >= date(2025, 1, 1):
            return "binance_spot_kline_us"
        return "binance_spot_kline_ms"


def _month_start(value: date) -> date:
    return date(value.year, value.month, 1)


def build_archive_locators(
    request: ArchiveRequest,
    *,
    base_url: str = "https://data.binance.vision",
) -> tuple[ArchiveLocator, ...]:
    """Build exact official Spot archive URLs; no universe-wide defaults."""
    parsed_base = urlsplit(base_url)
    if parsed_base.scheme != "https" or parsed_base.hostname != "data.binance.vision":
        raise ValueError("archive base URL must be the official HTTPS Binance Vision host")
    symbol = quote(request.symbol, safe="")
    interval = quote(request.interval, safe="")
    if request.period is ArchivePeriod.DAILY:
        dates: list[date] = []
        current = request.start_date
        while current <= request.end_date:
            dates.append(current)
            current += timedelta(days=1)
    else:
        dates = []
        current = _month_start(request.start_date)
        last_month = _month_start(request.end_date)
        while current <= last_month:
            dates.append(current)
            current = (
                date(current.year + 1, 1, 1)
                if current.month == 12
                else date(current.year, current.month + 1, 1)
            )

    locators: list[ArchiveLocator] = []
    for archive_date in dates:
        date_suffix = (
            archive_date.strftime("%Y-%m-%d")
            if request.period is ArchivePeriod.DAILY
            else archive_date.strftime("%Y-%m")
        )
        filename = f"{request.symbol}-{request.interval}-{date_suffix}.zip"
        path = (
            f"/data/spot/{request.period.value}/klines/{symbol}/{interval}/{filename}"
        )
        url = f"{base_url.rstrip('/')}{path}"
        locators.append(
            ArchiveLocator(
                request.symbol,
                request.interval,
                request.period,
                archive_date,
                filename,
                url,
                f"{url}.CHECKSUM",
            )
        )
    return tuple(locators)
