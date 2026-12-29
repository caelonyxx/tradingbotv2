"""Read-only adaptation of accepted Stage 6 account snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256

from momentum_research_lab.domain.identifiers import InstrumentId
from momentum_research_lab.domain.primitives import Money, TimestampNs
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes
from momentum_research_lab.optimization.constraints import AllocationWeight
from momentum_research_lab.portfolio.snapshots import AccountSnapshot


@dataclass(frozen=True, slots=True)
class PortfolioState:
    portfolio_id: str
    snapshot_id: str
    decision_timestamp: TimestampNs
    nav: Money
    available_cash: Money
    reserved_cash: Money
    current_weights: tuple[AllocationWeight, ...]
    ledger_sequence: int
    configuration_hash: str
    dataset_revision_references: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.portfolio_id.strip():
            raise ValueError("portfolio ID must be nonempty")
        for digest in (self.snapshot_id, self.configuration_hash):
            if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
                raise ValueError("portfolio snapshot/configuration IDs must be lowercase SHA-256")
        if self.nav.amount <= 0:
            raise ValueError("portfolio NAV must be positive")
        if (
            self.available_cash.currency != self.nav.currency
            or self.reserved_cash.currency != self.nav.currency
        ):
            raise ValueError("portfolio cash and NAV currencies must match")
        if self.ledger_sequence < 0:
            raise ValueError("portfolio ledger sequence must be nonnegative")
        instrument_ids = tuple(item.instrument_id for item in self.current_weights)
        if len(instrument_ids) != len(set(instrument_ids)):
            raise ValueError("current portfolio weights must have unique instruments")
        if instrument_ids != tuple(sorted(instrument_ids, key=str)):
            raise ValueError("current portfolio weights must be canonically ordered")
        if self.dataset_revision_references != tuple(
            sorted(set(self.dataset_revision_references))
        ):
            raise ValueError("portfolio dataset references must be unique and ordered")

    @classmethod
    def from_account_snapshot(
        cls,
        snapshot: AccountSnapshot,
        *,
        decision_timestamp: TimestampNs,
    ) -> PortfolioState:
        """Require a strict, same-timestamp, single-currency Stage 6 valuation snapshot."""
        if snapshot.valuation_status != "VALID":
            raise ValueError("non-valid Stage 6 valuation cannot enter optimization")
        if snapshot.timestamp_ns.value != decision_timestamp.value:
            raise ValueError("portfolio snapshot must match the optimization decision timestamp")
        if snapshot.nav.amount <= 0:
            raise ValueError("portfolio snapshot NAV must be positive")
        if snapshot.nav.currency != snapshot.cash.currency:
            raise ValueError("portfolio snapshot cash and NAV currencies must match")
        weights: list[AllocationWeight] = []
        seen: set[InstrumentId] = set()
        for position in snapshot.positions:
            if position.quantity == 0:
                continue
            if position.instrument_id in seen:
                raise ValueError("portfolio snapshot contains duplicate instrument positions")
            seen.add(position.instrument_id)
            if position.quote_currency != snapshot.nav.currency:
                raise ValueError("position quote currency must match portfolio NAV currency")
            if position.valuation_status != "VALID":
                raise ValueError("position valuation must be valid for optimization")
            market_value = position.market_value
            if market_value is None:
                raise ValueError("position market value is unavailable")
            with localcontext() as context:
                context.prec = 34
                weight = market_value / snapshot.nav.amount
            weights.append(AllocationWeight(position.instrument_id, weight))
        weights.sort(key=lambda item: str(item.instrument_id))
        snapshot_id = sha256(canonical_json_bytes(snapshot)).hexdigest()
        return cls(
            snapshot.account_id,
            snapshot_id,
            decision_timestamp,
            snapshot.nav,
            Money(snapshot.cash.available, snapshot.cash.currency),
            Money(snapshot.cash.reserved, snapshot.cash.currency),
            tuple(weights),
            snapshot.ledger_sequence,
            snapshot.configuration_hash,
            snapshot.dataset_revision_references,
        )
