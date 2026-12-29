# Stage 4.4 — Stateful Computation Framework

## Scope and public contract

Stage 4.4 provides general-purpose deterministic numerical state. It contains no strategy or signal logic. All operators expose `update`, `current`, `reset`, `snapshot`, and typed restoration through the explicit `OperatorRegistry`. Results carry a stable `OperatorStatus`, accepted-observation count, optional count-window size, warm-up requirement, timestamp and scalar validity mask.

The status vocabulary is `EMPTY`, `WARMING_UP`, `VALID`, `INVALID_INPUT` and `NUMERICALLY_UNSTABLE`. The scalar validity mask is true only for `VALID`. A missing result value never substitutes for the reason the result is unavailable.

## Input and window semantics

- Numerical state uses IEEE-754 binary64 (`float64`).
- Inputs must be finite real numbers; booleans, NaN, infinities and `None` are invalid.
- The default invalid-input policy is `REJECT`. `SKIP_INVALID` advances the timestamp watermark but does not append or count the observation. `RESET_ON_GAP` clears numerical state and records the gap timestamp. No zero substitution or forward fill occurs.
- Timestamps are optional nonnegative nanoseconds and must be nondecreasing; equal timestamps are permitted.
- Rolling windows count accepted observations, not calendar time. Every rolling operator reports its window size and requires a full window before returning `VALID`.
- A typed `TimeDurationWindowSpec` reserves explicit half-open time-window boundary semantics; a time-duration execution engine is not implemented in this chunk.

## Ring buffer and copy boundaries

The fixed-capacity ring buffer stores float64 values and int64 nanosecond timestamps. Append and overwrite are O(1). Logical iteration is chronological. `values()` and `validity_mask()` return read-only copies; callers cannot mutate internal storage. Only accepted finite values enter the buffer, so its stored validity mask is all true. Invalid observations are represented by operator status and policy, not hidden zero values.

## Operator definitions

| Operator | Convention |
|---|---|
| Welford accumulator | Incremental mean and M2; population variance uses M2/n; sample variance uses M2/(n−1) and is unavailable for n<2. |
| Rolling mean | Compensated add/remove sum; deterministic full rebase every 256 accepted updates. |
| Rolling variance | Anchored reversible Welford removal/addition; anchor is the first accepted value since reset; stable full-window recomputation every 256 accepted updates and whenever M2 becomes negative. Supports ddof 0 and 1. |
| Rolling covariance | Pairwise atomic alignment; sample covariance default (ddof 1), optional population (ddof 0); anchored reversible co-moment updates with the same 256-update rebase schedule. |
| EMA | `EMA_t = alpha*x_t + (1-alpha)*EMA_(t-1)`; default seed is the first valid observation; optional initial-SMA seed. Span N maps to alpha=2/(N+1). |
| EWMA variance | Decay lambda in [0,1). Zero-mean mode initializes with x₀² and follows vₜ=lambda*vₜ₋₁+(1-lambda)*xₜ². Recursive-mean mode initializes mean=x₀, variance=0 and uses the prior-mean innovation. Raw variance only; no annualization. |
| EWMA covariance | Pair-aligned recurrence. Zero-mean mode initializes with x₀y₀; recursive-mean mode initializes both means with the first pair and covariance at zero, then uses prior-mean cross-innovations. |
| Rolling extrema | Monotonic deques; equal values retain the oldest index, so duplicate expiration is deterministic. |
| Rolling quantile | Exact sorted bounded window; linear interpolation with h=(n−1)q. Insert/remove are O(N) in window size; no approximation. |

## Snapshot and restoration contract

Each operator snapshot contains schema version, stable operator type, implementation version, canonical parameters, parameter SHA-256, typed state and state SHA-256. Restoration verifies the hashes, exact operator type/version and operator-specific state invariants. The registry only restores explicitly registered types. Arbitrary Python object serialization and pickle are prohibited.

Snapshots preserve accepted count, invalid count, timestamp watermark, current status, window contents and numerical accumulators required for bitwise-equivalent continuation within the declared floating-point environment.

## Numerical determinism and dependencies

NumPy is used only for the fixed float64 ring-buffer storage and read-only copy boundaries. The update recurrences use Python float/IEEE-754 binary64 and explicit ordered operations. SciPy is not added: none of the Stage 4.4 incremental algorithms requires a SciPy routine, and adding an unused numerical dependency would increase the locked environment without improving correctness. Stage 4.5 reference implementations may use independent Python/NumPy calculations.

Bitwise equality across arbitrary NumPy, BLAS and compiler versions is not promised. Stage 4.5 defines numeric tolerances and verifies the declared environment. No Numba or other acceleration is introduced before correctness and benchmark baselines.

## Validation requirements

The computation coverage gate is 95%. Tests cover empty/warm-up/valid/invalid states, count-window wraparound, timestamps, duplicate extrema, monotonic and constant series, large offsets, missing/nonfinite inputs, paired covariance alignment, reset, snapshot tampering, restoration continuation and property-based comparison to independent direct-window calculations.

## Known boundaries

- Time-duration windows are specified but not executed.
- Exact rolling quantiles are O(N) per update.
- The numerical reference suite and end-to-end Stage 3 dataset parity belong to Stage 4.5.
- The repository currently contains no validated Stage 3 market-data fixture; Stage 4.5 must locate or add an explicitly versioned fixture before claiming the real-data end-to-end release gate.
