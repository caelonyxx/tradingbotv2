"""Combined scheduler, OMS, and authoritative ledger checkpoint."""

from dataclasses import dataclass

from momentum_research_lab.execution.oms.order_records import OrderManagerSnapshot
from momentum_research_lab.portfolio.ledger import LedgerCheckpoint
from momentum_research_lab.engine.scheduler.scheduler import SchedulerSnapshot


@dataclass(frozen=True, slots=True)
class ExecutionCheckpoint:
    schema_version: int
    account_id: str
    ledger: LedgerCheckpoint
    scheduler: SchedulerSnapshot
    oms: OrderManagerSnapshot
    execution_model_ids: tuple[str, ...]
    dataset_revision_ids: tuple[str, ...]
    configuration_hashes: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported combined execution checkpoint version")
        if not self.account_id.strip():
            raise ValueError("checkpoint account ID must be nonempty")
        if self.ledger.account_id != self.account_id:
            raise ValueError("checkpoint ledger account identity mismatch")
        if self.execution_model_ids != tuple(sorted(set(self.execution_model_ids))):
            raise ValueError("execution model identities must be unique and sorted")
        if self.dataset_revision_ids != tuple(sorted(set(self.dataset_revision_ids))):
            raise ValueError("dataset revision identities must be unique and sorted")
        if self.configuration_hashes != tuple(sorted(set(self.configuration_hashes))):
            raise ValueError("configuration hashes must be unique and sorted")
        expected_models = tuple(sorted({item.execution_model_id for item in self.oms.orders}))
        expected_revisions = tuple(
            sorted(
                {
                    str(item.intent.dataset_revision_id)
                    for item in self.oms.orders
                    if item.intent.dataset_revision_id is not None
                }
            )
        )
        expected_configs = tuple(
            sorted({item.intent.configuration_hash for item in self.oms.orders})
        )
        if self.execution_model_ids != expected_models:
            raise ValueError("checkpoint execution model provenance mismatch")
        if self.dataset_revision_ids != expected_revisions:
            raise ValueError("checkpoint dataset revision provenance mismatch")
        if self.configuration_hashes != expected_configs:
            raise ValueError("checkpoint configuration provenance mismatch")
