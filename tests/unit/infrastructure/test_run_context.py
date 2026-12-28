import pytest

from momentum_research_lab.domain.enums import Environment
from momentum_research_lab.domain.identifiers import ExperimentId, RunId
from momentum_research_lab.domain.primitives import TimestampNs
from momentum_research_lab.infrastructure.clock import FixedClock
from momentum_research_lab.infrastructure.run_context import (
    RunContext,
    create_run_context,
)

CONFIG_HASH = "a" * 64


def test_run_context_is_explicit_and_uses_injected_clock() -> None:
    clock = FixedClock(TimestampNs(1234), 50)
    context = create_run_context(
        configuration_hash=CONFIG_HASH,
        software_version="0.1.0",
        environment=Environment.TESTING,
        experiment_id=ExperimentId("experiment-1"),
        code_revision="deadbeef",
        random_seed=7,
        clock=clock,
        run_id=RunId("run-1"),
    )
    assert context.run_id == RunId("run-1")
    assert context.created_at_ns == TimestampNs(1234)
    assert context.experiment_id == ExperimentId("experiment-1")
    assert context.random_seed == 7


def test_run_context_rejects_invalid_reproducibility_metadata() -> None:
    with pytest.raises(ValueError):
        RunContext(
            RunId("run-1"),
            "not-a-hash",
            "0.1.0",
            TimestampNs(1),
            Environment.TESTING,
        )
    with pytest.raises(ValueError):
        create_run_context(
            configuration_hash=CONFIG_HASH,
            software_version="0.1.0",
            environment=Environment.TESTING,
            random_seed=-1,
        )


def test_run_context_factory_generates_unique_explicit_run_ids() -> None:
    first = create_run_context(
        configuration_hash=CONFIG_HASH,
        software_version="0.1.0",
        environment=Environment.TESTING,
        clock=FixedClock(TimestampNs(1)),
    )
    second = create_run_context(
        configuration_hash=CONFIG_HASH,
        software_version="0.1.0",
        environment=Environment.TESTING,
        clock=FixedClock(TimestampNs(1)),
    )
    assert first.run_id != second.run_id
