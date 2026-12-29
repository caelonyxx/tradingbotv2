"""Named, reproducible transaction-cost sensitivity scenarios."""

from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

from momentum_research_lab.execution.config import ExecutionConfig
from momentum_research_lab.infrastructure.serialization import canonical_json_bytes


@dataclass(frozen=True, slots=True)
class CostScenario:
    scenario_id: str
    commission_bps_per_side: Decimal
    slippage_bps_per_side: Decimal

    def __post_init__(self) -> None:
        if not self.scenario_id.strip():
            raise ValueError("cost scenario ID must be nonempty")
        for value in (self.commission_bps_per_side, self.slippage_bps_per_side):
            if not value.is_finite() or value < 0:
                raise ValueError("cost scenario basis points must be finite and nonnegative")

    def to_manifest_record(self) -> dict[str, str]:
        return {
            "cost_scenario_id": self.scenario_id,
            "commission_bps_per_side": str(self.commission_bps_per_side),
            "slippage_bps_per_side": str(self.slippage_bps_per_side),
        }

    @property
    def configuration_hash(self) -> str:
        return sha256(canonical_json_bytes(self.to_manifest_record())).hexdigest()

    def to_execution_config(self) -> ExecutionConfig:
        return ExecutionConfig(
            commission_bps=self.commission_bps_per_side,
            slippage_bps=self.slippage_bps_per_side,
        )


LOW_COST = CostScenario("LOW_COST", Decimal("5"), Decimal("2"))
BASELINE = CostScenario("BASELINE", Decimal("10"), Decimal("5"))
HIGH_COST = CostScenario("HIGH_COST", Decimal("20"), Decimal("10"))
STRESS = CostScenario("STRESS", Decimal("30"), Decimal("20"))
COST_SCENARIOS = (LOW_COST, BASELINE, HIGH_COST, STRESS)
