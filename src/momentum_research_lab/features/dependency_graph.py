"""Deterministic feature dependency graph and topological ordering."""

from collections import defaultdict
from collections.abc import Iterable

from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.registry import FeatureRegistration


class FeatureDependencyGraph:
    def __init__(self, registrations: Iterable[FeatureRegistration]) -> None:
        self._registrations = {
            (item.feature_id, item.feature_version): item for item in registrations
        }
        if not self._registrations:
            self._ordered: tuple[FeatureRegistration, ...] = ()
            return
        indegree = {key: 0 for key in self._registrations}
        children: dict[tuple[FeatureId, str], set[tuple[FeatureId, str]]] = defaultdict(set)
        for key, registration in self._registrations.items():
            for dependency in registration.metadata.dependencies:
                dep_key = (dependency.feature_id, dependency.feature_version)
                if dep_key not in self._registrations:
                    raise ValueError(
                        "missing feature dependency: "
                        f"{dependency.feature_id}@{dependency.feature_version}"
                    )
                if key not in children[dep_key]:
                    children[dep_key].add(key)
                    indegree[key] += 1
        ready = sorted(
            (key for key, degree in indegree.items() if degree == 0),
            key=lambda item: (str(item[0]), item[1]),
        )
        ordered: list[FeatureRegistration] = []
        while ready:
            key = ready.pop(0)
            ordered.append(self._registrations[key])
            for child in sorted(children[key], key=lambda item: (str(item[0]), item[1])):
                indegree[child] -= 1
                if indegree[child] == 0:
                    ready.append(child)
                    ready.sort(key=lambda item: (str(item[0]), item[1]))
        if len(ordered) != len(self._registrations):
            raise ValueError("feature dependency graph contains a cycle")
        self._ordered = tuple(ordered)

    @property
    def ordered(self) -> tuple[FeatureRegistration, ...]:
        return self._ordered
