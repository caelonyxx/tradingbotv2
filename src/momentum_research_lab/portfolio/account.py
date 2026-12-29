"""Portfolio account identity and immutable accounting policy."""

from dataclasses import dataclass
from enum import StrEnum

from momentum_research_lab.domain.primitives import Currency, Money, TimestampNs


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CLOSED = "CLOSED"


class CostBasisMethod(StrEnum):
    WEIGHTED_AVERAGE = "WEIGHTED_AVERAGE"


@dataclass(frozen=True, slots=True)
class PortfolioAccount:
    account_id: str
    account_currency: Currency
    initial_capital: Money
    creation_timestamp_ns: TimestampNs
    configuration_hash: str
    accounting_policy_version: str = "1"
    cost_basis_method: CostBasisMethod = CostBasisMethod.WEIGHTED_AVERAGE
    status: AccountStatus = AccountStatus.ACTIVE

    def __post_init__(self) -> None:
        if not self.account_id.strip():
            raise ValueError("account_id must be nonempty")
        if self.initial_capital.currency != self.account_currency:
            raise ValueError("initial capital must use account currency")
        if self.initial_capital.amount <= 0:
            raise ValueError("initial capital must be positive")
        if len(self.configuration_hash) != 64 or any(
            char not in "0123456789abcdef" for char in self.configuration_hash
        ):
            raise ValueError("configuration_hash must be lowercase SHA-256")
        if not self.accounting_policy_version.strip():
            raise ValueError("accounting_policy_version must be nonempty")
