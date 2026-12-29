# Stage 5 — Feature and Strategy Invariants

| Invariant | Requirement | Verification |
|---|---|---|
| INV-Q001 | No future feature inputs | Future perturbation tests |
| INV-Q002 | Feature availability is no earlier than all inputs | FeatureResult availability assertions |
| INV-Q003 | Feature version identifies its mathematical definition | Registry metadata tests |
| INV-Q004 | Dependency graph is acyclic | Graph construction tests |
| INV-Q005 | Feature state is instrument-isolated | Multi-instrument state tests |
| INV-Q006 | Feature state is dataset-revision-isolated | Revision isolation tests |
| INV-Q007 | Warm-up requirements are enforced | First-valid-index golden tests |
| INV-Q008 | Invalid inputs cannot generate valid outputs | Invalid input tests |
| INV-Q009 | No undocumented imputation | Missing-bar and missing-field tests |
| INV-Q010 | Independent mathematical reference parity is mandatory | Feature reference differential tests |
| INV-Q011 | Cache identity includes all result-affecting dependencies | Cache identity and revision tests |
| INV-Q012 | 28D momentum requires 29 contiguous closes | Momentum golden tests |
| INV-Q013 | Momentum threshold is strictly greater than zero | Positive/zero/negative tests |
| INV-Q014 | Invalid signal is not equivalent to FLAT | Strategy invalidity tests |
| INV-Q015 | Decisions occur after input availability | StrategyContext validation |
| INV-Q016 | Targets are eligible only at next valid daily open | Timing boundary tests |
| INV-Q017 | Strategy cannot mutate portfolio accounting | Side-effect-free strategy interface |
| INV-Q018 | Historical universe membership is PIT-valid | Stage 5.4 universe tests |
| INV-Q019 | Universe completeness policy is explicit | Stage 5.4 completeness tests |
| INV-Q020 | Instrument iteration order cannot change targets | Stage 5.4 permutation tests |
| INV-Q021 | Baseline allocation remains long-only | Stage 5.4 weight properties |
| INV-Q022 | Baseline gross exposure cannot exceed one | Stage 5.4 exposure properties |
| INV-Q023 | Zero active signals produce zero exposure | Stage 5.4 all-flat fixture |
| INV-Q024 | Empty eligible universe is not a valid zero portfolio | Stage 5.4 empty-universe test |
| INV-Q025 | Target proposal is distinct from actual inventory | Proposal schema and accounting boundary tests |

Stage 5.4 invariants remain pending until the portfolio target-proposal subsystem is implemented and tested.
