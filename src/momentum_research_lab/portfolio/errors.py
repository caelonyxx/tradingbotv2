"""Stable portfolio-accounting failures."""


class PortfolioAccountingError(Exception):
    """Base class for rejected or inconsistent accounting operations."""


class InsufficientCashError(PortfolioAccountingError):
    """A transaction would spend more available cash than the account owns."""


class InsufficientInventoryError(PortfolioAccountingError):
    """A sale would create negative inventory."""


class DuplicateTransactionError(PortfolioAccountingError):
    """A transaction identity was reused or already applied."""


class ReconciliationError(PortfolioAccountingError):
    """Authoritative financial state failed reconciliation."""


class ValuationError(PortfolioAccountingError):
    """A strict valuation cannot be produced from the available marks."""
