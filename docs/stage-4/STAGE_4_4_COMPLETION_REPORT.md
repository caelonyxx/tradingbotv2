# Stage 4.4 — Stateful Numerical Computation

**Status:** PASS_WITH_DOCUMENTED_LIMITATIONS  
**Target:** `caelonyxx/tradingbotv2`  
**Branch:** `stage-4/chunk-4.4-stateful-computation`  
**Validated implementation commit:** `70881451bfc7952bd99e706cf1a9884cfd337ac9`  
**Final matrix run:** `52329195428`

## Delivered

- Fixed-capacity NumPy float64 ring buffer with O(1) append/eviction, chronological access, optional nanosecond timestamps, read-only values and validity-mask copies, and versioned snapshot reconstruction.
- Shared operator contract with monotonic timestamp validation, accepted/invalid counters, deterministic reset, and explicit `REJECT`, `SKIP_INVALID`, and `RESET_ON_GAP` policies.
- Expanding Welford mean and population/sample variance.
- Rolling mean with compensated updates and deterministic rebasing.
- Rolling population/sample variance and pair-aligned covariance using anchored reversible moments and deterministic rebasing.
- EMA with first-valid and initial-SMA seed policies.
- EWMA variance and covariance with explicit zero-mean and recursive-mean conventions.
- Rolling minimum/maximum using monotonic deques and rolling quantile using exact sorted-window interpolation.
- Typed operator snapshots with canonical serialization, SHA-256 integrity checks, explicit schema/version validation, and a closed restore registry. No arbitrary class imports or pickle reconstruction are used.
- A dedicated Stage 4 computation coverage gate requiring at least 95%.

## Numerical and state contracts

- Booleans are rejected as numeric observations and timestamps.
- Non-finite inputs are rejected or handled only by the selected invalid-input policy; they are never silently replaced with zero.
- Paired observations are accepted or rejected atomically.
- Equal timestamps are permitted; decreasing timestamps fail.
- Warm-up, empty, invalid-input, valid, and numerically-unstable results are distinct states.
- Snapshot restore validates operator identity, version, parameters, state hashes, counters, buffer lengths, and accumulator consistency.
- Numerical overflow remains explicitly invalid; current-state access does not relabel an unstable EWMA state as valid.
- SciPy is not required by the delivered operators. NumPy is bounded below 2.4 because the newer NumPy stubs use syntax incompatible with this repository's Python 3.11 mypy target; the lock refresh resolves the compatible NumPy 2.3.5 release.

## Validation evidence

The most recent completed full-suite run before the NumPy compatibility pin reported:

| Gate | Result |
|---|---:|
| Full repository tests | 545 passed per Python version |
| Dedicated computation tests | 85 passed |
| Dedicated computation coverage | 99% |
| Event-engine coverage | Passed |
| Scheduler coverage | Passed |
| Replay coverage | Passed |
| Ruff lint | Passed |
| Ruff formatting | Passed after the final EWMA formatting correction |

The final Python 3.11/3.12/3.13 matrix passed against the bounded NumPy 2.3.5 dependency and refreshed lockfile. Each version passed the full test suite, all four coverage gates, Ruff lint, Ruff formatting, and strict mypy.

## Boundaries and deferred acceptance work

- Count-based rolling windows are implemented. The time-duration window specification is reserved and does not claim to implement time-window aggregation.
- No strategy/alpha logic, portfolio accounting, OMS, execution simulation, or live connectivity is introduced.
- Stage 4.5 remains a separate acceptance gate for independent numerical references, differential/adversarial testing, future-event perturbation, restart parity, and Stage 3 dataset-level integration. Implementations must not serve as their own numerical references.

## Acceptance decision

**PASS_WITH_DOCUMENTED_LIMITATIONS.** The full Python 3.11, 3.12, and 3.13 matrix passed. The count-based stateful computation implementation is accepted for Stage 4.4. The reserved duration-window contract and Stage 4.5 independent numerical/dataset parity work remain explicitly outside this acceptance.
