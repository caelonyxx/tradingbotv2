"""Scheduler-driven fill processing façade."""

from dataclasses import dataclass

from momentum_research_lab.execution.oms.order_manager import OrderManager
from momentum_research_lab.execution.oms.models import SimulatedFillRecord
from momentum_research_lab.execution.prices import ExecutionPrice
from momentum_research_lab.engine.scheduler.scheduler import SchedulerStep


@dataclass(frozen=True, slots=True)
class FillProcessingResult:
    scheduled_event_ids: tuple[str, ...]
    scheduler_steps: tuple[SchedulerStep, ...]
    fills: tuple[SimulatedFillRecord, ...]


class FillProcessor:
    """Generate fills from a configured model and commit them only through EventScheduler."""

    def __init__(self, manager: OrderManager) -> None:
        self.manager = manager

    def process_open(
        self, order_id: str, execution_price: ExecutionPrice
    ) -> FillProcessingResult:
        before = {str(item.fill.fill_id) for item in self.manager.fills}
        events = self.manager.schedule_fills(order_id, execution_price)
        steps: list[SchedulerStep] = []
        for _ in events:
            step = self.manager.process_next()
            if step is None:
                raise RuntimeError("scheduled fill event disappeared from the scheduler")
            steps.append(step)
        after = tuple(
            item for item in self.manager.fills if str(item.fill.fill_id) not in before
        )
        return FillProcessingResult(
            tuple(str(item.event_id) for item in events),
            tuple(steps),
            after,
        )
