"""Public-source instrument metadata loading."""

from momentum_research_lab.data.adapters.binance.exchange_info import ExchangeInfoClient
from momentum_research_lab.data.instruments.registry import InstrumentRegistry
from momentum_research_lab.domain.identifiers import SourceId
from momentum_research_lab.domain.instruments import InstrumentIdentity
from momentum_research_lab.infrastructure.clock import Clock


def load_binance_instrument(
    registry: InstrumentRegistry,
    identity: InstrumentIdentity,
    *,
    source_id: SourceId,
    revision_seq: int,
    client: ExchangeInfoClient | None = None,
) -> str:
    """Fetch one public current exchangeInfo snapshot and persist its provenance."""
    exchange_info = client or ExchangeInfoClient(clock=None if client is None else None)
    snapshot = exchange_info.fetch_symbol(identity.venue_symbol)
    document = registry.register_exchange_snapshot(
        identity,
        snapshot,
        source_id=source_id,
        revision_seq=revision_seq,
    )
    return document.metadata.revision_id
