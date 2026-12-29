"""Resolve target weights and actual holdings without mutating either source."""

from decimal import Decimal

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.portfolio.snapshots import AccountSnapshot
from momentum_research_lab.strategies.multi_instrument import TargetPortfolioProposal


def resolve_target_weights(
    proposal: TargetPortfolioProposal,
) -> dict[InstrumentId, Decimal]:
    return {instrument_id: weight.value for instrument_id, weight in proposal.weights}


def resolve_current_quantities(snapshot: AccountSnapshot) -> dict[InstrumentId, Decimal]:
    return {
        position.instrument_id: position.quantity
        for position in snapshot.positions
        if position.quantity > 0
    }
