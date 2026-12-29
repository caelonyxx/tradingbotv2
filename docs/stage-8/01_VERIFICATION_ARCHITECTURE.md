# Stage 8 — Verification Architecture and Evidence Contract

**Project:** Momentum Research Lab / TradingBotV2  
**Stage:** 08  
**Status:** Architecture baseline; chunk 8.1 implementation follows  
**Dependency:** Accepted Stage 1–7 contracts and `docs/stage-8/00_REPOSITORY_RECONNAISSANCE.md`

## 1. Design principles

The verification subsystem is an independent observer. It consumes immutable, versioned inputs and produces evidence; it does not repair production data, mutate accounts, change strategy parameters, alter historical outputs or submit execution actions.

Independence is enforced structurally:

- Reference formulas use primitive scalar/sequence inputs and do not import production feature, covariance, risk, cost-basis or ledger functions.
- Expected accounting values are derived from hand-calculated Decimal equations and controlled fill sequences.
- Verification adapters may read public immutable domain records, but they do not call the production routine whose output they are checking to derive the expected result.
- Reconciliation compares independently derived quantities across subsystem boundaries, not two projections from the same calculation path.
- Every tolerance is explicit, dimensionally appropriate and scale-aware. Exact Decimal and discrete state comparisons remain exact.

## 2. Verification package boundaries

The package namespace is `momentum_research_lab.verification`.

Planned modules:

| Module | Responsibility |
|---|---|
| `references.py` | Pure independent mathematical references for Stage 5 feature formulas and Stage 7 portfolio calculations |
| `evidence.py` | Immutable evidence record, category, severity, result and diagnostic schema |
| `registry.py` | Deterministic append-only evidence registry with duplicate identity and ordering checks |
| `temporal.py` | Availability and future-perturbation audit interfaces |
| `accounting.py` | Independent Decimal ledger scenario model and cross-stage reconciliation |
| `reproducibility.py` | Environment, dependency, configuration and artifact identity |
| `certification.py` | Deterministic release policy consuming complete evidence only |

Chunk 8.1 implements only the reference and evidence foundations needed by its acceptance tests. Later modules are introduced in their specified sequence, not as placeholders.

## 3. Evidence record contract

Each evidence record is immutable and contains:

- `evidence_id`: SHA-256 identity of canonical evidence content.
- `chunk`: one of 8.1–8.6.
- `subsystem`: explicit Stage 1–7 owner.
- `category`: mathematical, temporal, accounting, robustness, reproducibility, regression, static-analysis or operational.
- `test_or_audit_id`: stable test/audit identifier.
- `executed_at_ns`: UTC epoch nanoseconds, supplied by the caller.
- `repository_commit`: full 40-character Git commit.
- `input_snapshot_id`: immutable source snapshot identity or explicit not-applicable reason.
- `result`: PASS, FAIL, INDETERMINATE or NOT_RUN.
- `severity`: CRITICAL, HIGH, MEDIUM or LOW.
- `diagnostic`: nonempty explanation including expected/observed context on failure.
- `artifact_location`: stable repository-relative or externally content-addressed evidence location.

Evidence identity excludes wall-clock generation fields only where the canonical evidence policy explicitly marks them as execution metadata; the registry must retain those fields while avoiding accidental identity collisions. Evidence records are never overwritten. Conflicting content under one evidence ID is an integrity error.

## 4. Severity and result semantics

Severity and result are separate axes:

- CRITICAL: mathematical, temporal, accounting or system-integrity failure.
- HIGH: material reliability, reproducibility or accepted-contract failure.
- MEDIUM: significant unresolved issue requiring explicit resolution or acceptance.
- LOW: documented non-blocking issue with no demonstrated impact.

Result values are explicit:

- PASS: the exact stated check completed and met its criterion.
- FAIL: the check ran and demonstrated a violation.
- INDETERMINATE: required input/evidence was absent, invalid or insufficient.
- NOT_RUN: the check has not been executed.

No result may be inferred from test-suite success alone. Missing mandatory evidence is not PASS. An evidence record must state the commit and input snapshot actually tested.

## 5. Tolerance policy

- Decimal accounting and integer timestamp/order identities use exact equality unless an accepted contract explicitly defines rounding.
- Stage 5 float64 feature parity uses the accepted relative tolerance (10^{-12}) and absolute tolerance (10^{-14}), except categorical values and exact Decimal momentum direction, which use exact equality.
- Stage 7 risk and covariance checks use their accepted explicit numerical policy. Verification references report raw residuals and compare against the exact configured tolerance; they do not silently widen production tolerances.
- Stage 4 numerical operators use independent direct recomputation and a scale-aware tolerance derived from the operator's documented parity profile. Degenerate, singular, non-finite and overflow cases are classified rather than coerced to zero.

## 6. Evidence registry lifecycle

1. An audit/test constructs an immutable evidence record with explicit input and commit identity.
2. The registry validates schema, category/chunk compatibility, SHA-256 identity and duplicate consistency.
3. Records are appended in deterministic canonical order; an identical repeat is idempotent, conflicting duplicate identity fails.
4. Registry snapshots are immutable and content-addressed.
5. Later release certification consumes a snapshot and evaluates required category coverage, unresolved severity and evidence freshness. It never mutates prior evidence.

Chunk 8.1 may produce machine-readable evidence fixtures and a human-readable report. The complete registry API and final release policy belong to 8.6 and must not be prematurely implemented.

## 7. Stage sequencing

- 8.1: independent mathematical/numerical verification.
- 8.2: temporal integrity and look-ahead detection.
- 8.3: accounting and cross-stage reconciliation.
- 8.4: adversarial robustness and sensitivity.
- 8.5: determinism and reproducibility.
- 8.6: evidence registry, certification and release manifest.

A completed chunk is not a certified system. A passing CI pipeline is evidence for the code tested, not proof of all mandatory categories. Full certification is prohibited while any mandatory category is incomplete or any blocking defect remains.
