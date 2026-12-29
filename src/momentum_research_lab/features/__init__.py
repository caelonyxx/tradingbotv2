"""Typed feature research framework."""

from momentum_research_lab.features.base import Feature, FeatureComputation, FeatureState
from momentum_research_lab.features.cache import FeatureCache, FeatureCacheKey
from momentum_research_lab.features.dependency_graph import FeatureDependencyGraph
from momentum_research_lab.features.event_handler import (
    FeatureBarCloseHandler,
    PinnedRevisionBarResolver,
)
from momentum_research_lab.features.execution_context import FeatureContext, FeatureObservation
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureMetadata
from momentum_research_lab.features.orchestration import (
    FeatureBatch,
    FeatureOrchestrator,
    FeatureStateKey,
)
from momentum_research_lab.features.registry import (
    FeatureRegistry,
    FeatureRegistrySnapshot,
)
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus

__all__ = [
    "Feature",
    "FeatureBarCloseHandler",
    "FeatureBatch",
    "FeatureCache",
    "FeatureCacheKey",
    "FeatureComputation",
    "FeatureContext",
    "FeatureDependencyGraph",
    "FeatureId",
    "FeatureMetadata",
    "FeatureObservation",
    "FeatureOrchestrator",
    "FeatureRegistry",
    "FeatureRegistrySnapshot",
    "FeatureResult",
    "FeatureState",
    "FeatureStateKey",
    "FeatureValidity",
    "FeatureValidityStatus",
    "PinnedRevisionBarResolver",
]
