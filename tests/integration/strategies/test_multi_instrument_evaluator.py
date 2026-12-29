from __future__ import annotations

import pytest

from momentum_research_lab.domain.enums import MarketDataInterval
from momentum_research_lab.domain.identifiers import (
    DatasetId,
    DatasetRevisionId,
    InstrumentId,
    RunId,
    StrategyId,
    VenueId,
)
from momentum_research_lab.domain.primitives import Currency, TimestampNs
from momentum_research_lab.features.catalog import register_initial_feature_library
from momentum_research_lab.features.identifiers import FeatureId
from momentum_research_lab.features.metadata import FeatureValueType
from momentum_research_lab.features.registry import FeatureRegistry
from momentum_research_lab.features.results import FeatureResult
from momentum_research_lab.features.validity import FeatureValidity, FeatureValidityStatus
from momentum_research_lab.engine.scheduler.barrier import BarrierStatus, SimulationBarrier
from momentum_research_lab.strategies.context import StrategyContext
from momentum_research_lab.strategies.momentum_28d.config import MOMENTUM_28D_PARAMETER_SCHEMA
from momentum_research_lab.strategies.momentum_28d.strategy import Momentum28Strategy
from momentum_research_lab.strategies.portfolio.coordination import coordinate_proposal
from momentum_research_lab.strategies.portfolio.evaluator import evaluate_completed_daily_barrier
from momentum_research_lab.strategies.registry import StrategyRegistry
from momentum_research_lab.strategies.universe import (
    UniverseInstrument,
    UniverseStatus,
    make_universe_snapshot,
)

DAY_NS = 86_400_000_000_000
DECISION_NS = TimestampNs(29 * DAY_NS + 5)
EXECUTION_NS = TimestampNs(30 * DAY_NS)
CONFIG_HASH = "c" * 64
FEATURE_ID = FeatureId("momentum.close_return.28d")


def _context(symbol: str, *, valid: bool) -> StrategyContext:
    instrument_id = InstrumentId(symbol)
    venue_id = VenueId("binance_spot")
    dataset_id = DatasetId("daily-bars")
    revision_id = DatasetRevisionId("daily-rev-1")
    status = (
        FeatureValidityStatus.VALID
        if valid
        else FeatureValidityStatus.WARMING_UP
    )
    result = FeatureResult.create(
        feature_id=FEATURE_ID,
        feature_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=venue_id,
        interval=MarketDataInterval.ONE_DAY,
        observation_ts_ns=TimestampNs(29 * DAY_NS),
        available_at_ns=DECISION_NS,
        computed_at_ns=DECISION_NS,
        value=0.12 if valid else None,
        value_type=FeatureValueType.NUMERIC,
        unit="decimal_return",
        validity=(
            FeatureValidity(status)
            if valid
            else FeatureValidity(status, "WARMUP_INCOMPLETE", "insufficient contiguous history")
        ),
        parameter_hash="b" * 64,
        configuration_hash=CONFIG_HASH,
        numerical_policy_version="float64-stage5-v1",
        implementation_version="1.0.0",
        dataset_id=dataset_id,
        dataset_revision_id=revision_id,
        lineage_digest="d" * 64,
        input_count=29 if valid else 0,
        warmup_required=29,
        warmup_observed=29 if valid else 0,
        exact_sign=1 if valid else None,
    )
    return StrategyContext(
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        instrument_id=instrument_id,
        venue_id=venue_id,
        interval=MarketDataInterval.ONE_DAY,
        quote_currency=Currency("USDT"),
        instrument_type="SPOT",
        decision_ts_ns=DECISION_NS,
        eligible_execution_ts_ns=EXECUTION_NS,
        feature_results=(result,),
        dataset_id=dataset_id,
        dataset_revision_id=revision_id,
        instrument_metadata_revision="meta-" + symbol,
        universe_revision="universe-r1",
        configuration_hash=CONFIG_HASH,
        run_id=RunId("stage54-integration"),
        causation_event_id="bar-close-" + symbol,
    )


def test_registered_momentum_evaluation_keeps_valid_instrument_when_peer_invalid() -> None:
    feature_registry = FeatureRegistry()
    register_initial_feature_library(feature_registry)
    strategy_registry = StrategyRegistry(feature_registry)
    strategy_registry.register(
        Momentum28Strategy(),
        MOMENTUM_28D_PARAMETER_SCHEMA,
    )
    universe = make_universe_snapshot(
        revision="universe-r1",
        decision_ts_ns=DECISION_NS,
        quote_currency=Currency("USDT"),
        instruments=(
            UniverseInstrument(
                InstrumentId("BTCUSDT"), VenueId("binance_spot"), Currency("USDT"),
                "SPOT", UniverseStatus.ACTIVE, "meta-BTCUSDT",
            ),
            UniverseInstrument(
                InstrumentId("ETHUSDT"), VenueId("binance_spot"), Currency("USDT"),
                "SPOT", UniverseStatus.ACTIVE, "meta-ETHUSDT",
            ),
        ),
    )
    contexts = (_context("ETHUSDT", valid=False), _context("BTCUSDT", valid=True))
    incomplete_barrier = SimulationBarrier("daily-29", DECISION_NS)
    with pytest.raises(ValueError, match="completed Stage 4 barrier"):
        evaluate_completed_daily_barrier(
            barrier=incomplete_barrier,
            universe=universe,
            contexts=contexts,
            strategy_registry=strategy_registry,
        )
    completed_barrier = SimulationBarrier(
        "daily-29", DECISION_NS, BarrierStatus.COMPLETED, processed_event_count=3
    )
    batch = evaluate_completed_daily_barrier(
        barrier=completed_barrier,
        universe=universe,
        contexts=contexts,
        strategy_registry=strategy_registry,
    )
    report, result = coordinate_proposal(
        universe=universe,
        batch=batch,
        strategy_id=StrategyId("momentum_28d"),
        strategy_version="1.0.0",
        eligible_execution_ts_ns=EXECUTION_NS,
        configuration_hash=CONFIG_HASH,
    )
    assert report.valid_count == 1
    assert report.invalid_count == 1
    assert report.long_count == 1
    assert result.proposal is not None
    weights = {str(key): value.value for key, value in result.proposal.target_weights}
    assert weights == {"BTCUSDT": 1, "ETHUSDT": 0}
    assert result.proposal.excluded_instruments[0].reason_code == "WARMUP_INCOMPLETE"
