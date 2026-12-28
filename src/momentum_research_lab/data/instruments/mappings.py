"""Explicit canonical instrument identity mapping helpers."""

from momentum_research_lab.domain.identifiers import InstrumentId, VenueId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.domain.primitives import Currency


def create_identity(
    *,
    instrument_id: InstrumentId,
    venue_id: VenueId,
    canonical_symbol: str,
    venue_symbol: str,
    base_asset: str,
    quote_asset: str,
) -> InstrumentIdentity:
    """Create identity only from an explicit canonical ID mapping; never infer IDs from symbols."""
    return InstrumentIdentity(
        instrument_id=instrument_id,
        venue_id=venue_id,
        canonical_symbol=canonical_symbol,
        venue_symbol=venue_symbol,
        base_currency=Currency(base_asset),
        quote_currency=Currency(quote_asset),
    )
