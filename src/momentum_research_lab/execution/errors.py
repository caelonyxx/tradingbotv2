"""Stable failures for deterministic rebalancing and cash scaling."""


class RebalanceError(Exception):
    """Base class for rejected rebalance planning inputs."""


class InvalidProposalError(RebalanceError):
    """The target proposal is not eligible for execution planning."""


class InconsistentDecisionBoundaryError(RebalanceError):
    """Proposal, account snapshot and price inputs refer to different boundaries."""


class UnsupportedHistoricalConstraintsError(RebalanceError):
    """Required historical instrument constraints cannot be established."""


class MissingExecutionPriceError(RebalanceError):
    """A required next-open execution reference is unavailable."""
