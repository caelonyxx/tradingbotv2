# Stage 6 — Implementation Traceability

**Status:** Implementation in progress

| Specification area | Target implementation | Required evidence |
|---|---|---|
| Order lifecycle FSM | execution/oms/state_machine.py | Transition table and invalid-transition tests |
| Order records and quantities | execution/oms/order_records.py | Leaves/cumulative invariants |
| OMS manager | execution/oms/order_manager.py | Lifecycle, idempotency and restart tests |
| Transition history | execution/oms/transitions.py, history.py | Append-only ordered history |
| Rejection/expiration | rejection.py, expiration.py | Structured failure and expiry tests |
| Simulated fill provenance | fills.py | Canonical Fill wrapper, deterministic identity |
| Fill models | fill_models.py | Next-open assumed full fill; capacity-limited fixture |
| Fill application | fill_processing.py | Stage 6.1 ledger exactly-once integration |
| Execution reports/events | execution_reports.py | Stage 4 typed event payload and cost report |
| OMS reconciliation | reconciliation.py | OMS/ledger quantity, fill-ID, cash, fee and PnL checks |
| Scheduler/replay | Stage 4 EventScheduler and EventBus | Deterministic replay and checkpoint restore |
| Financial invariants | docs/stage-6/05_FINANCIAL_INVARIANTS.md | Every invariant maps to automated tests |
| Failure semantics | docs/stage-6/06_FAILURE_AND_RECOVERY_SEMANTICS.md | Fail-closed behavior and recovery evidence |
| Adversarial coverage | docs/stage-6/08_ADVERSARIAL_TEST_PLAN.md | Deterministic adversarial tests |

The Stage 6.4 acceptance gate requires full Python 3.11/3.12/3.13 CI, dedicated OMS/fill-model coverage, Ruff lint and formatting, strict mypy, deterministic replay and exact ledger reconciliation.
