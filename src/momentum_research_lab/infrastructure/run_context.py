"""Immutable, explicitly-created execution context."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import uuid4

from momentum_research_lab.domain.enums import Environment
from momentum_research_lab.domain.identifiers import ExperimentId, RunId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import Clock, SystemClock


@dataclass(frozen=True, slots=True)
class RunContext:
    """Reproducibility and correlation metadata for one execution."""

    run_id: RunId
    configuration_hash: str
    software_version: str
    created_at_ns: TimestampNs
    environment: Environment
    experiment_id: ExperimentId | None = None
    code_revision: str | None = None
    random_seed: int | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{64}", self.configuration_hash):
            raise ValueError("configuration_hash must be a lowercase SHA-256 digest")
        if not self.software_version.strip():
            raise ValueError("software_version must not be empty")
        if self.code_revision is not None and not self.code_revision.strip():
            raise ValueError("code_revision must be None or non-empty")
        if self.random_seed is not None and (
            isinstance(self.random_seed, bool)
            or not isinstance(self.random_seed, int)
            or self.random_seed < 0
            or self.random_seed > 2**32 - 1
        ):
            raise ValueError("random_seed must be an unsigned 32-bit integer or None")


def create_run_context(
    *,
    configuration_hash: str,
    software_version: str,
    environment: Environment,
    experiment_id: ExperimentId | None = None,
    code_revision: str | None = None,
    random_seed: int | None = None,
    clock: Clock | None = None,
    run_id: RunId | None = None,
) -> RunContext:
    """Create a run context explicitly, with injectable time and identity."""
    selected_clock = clock or SystemClock()
    selected_id = run_id or RunId(str(uuid4()))
    return RunContext(
        run_id=selected_id,
        configuration_hash=configuration_hash,
        software_version=software_version,
        created_at_ns=selected_clock.now_ns(),
        environment=environment,
        experiment_id=experiment_id,
        code_revision=code_revision,
        random_seed=random_seed,
    )
