# Stage 5.2 — 28-Day Momentum Strategy Migration

**Status:** ACCEPTED — Python 3.11/3.12/3.13 quality gates passed on 2026-12-29  
**Strategy ID:** `momentum_28d_long_flat`  
**Strategy version:** `1.0.0`  
**Reference feature:** `momentum.close_return.28d@1.0.0`  
**Decision direction:** LONG / FLAT only  
**Execution/accounting:** excluded; Stage 6 owns fills, holdings and PnL

## 1. Authority and parity scope

Stage 1 `02_QUANTITATIVE_SPECIFICATION.md` §2 is authoritative. It defines:

[
M_{i,t}^{28} = \frac{C_{i,t}}{C_{i,t-28}} - 1
]

[
S_{i,t} =
\begin{cases}
LONG & C_{i,t} > C_{i,t-28} \\
FLAT & C_{i,t} \le C_{i,t-28} \\
INVALID & \text{required input invalid}
\end{cases}
]

The Stage 1 comparison is explicitly performed on Decimal source prices. Positive prices make the exact Decimal comparison equivalent to the sign of the ratio return, without relying on float rounding.

No source-code implementation of this original strategy was located. Stage 1's completion report records LIM-01 (legacy source absent); the separate protected legacy repository contains a different research strategy. Accordingly, this chunk proves **mathematical and signal parity against the Stage 1 specification**, not source-code parity against unavailable code. Legacy accounting/performance parity remains out of scope and belongs to Stage 6.

## 2. Feature contract

### 2.1 Numeric return

The registered feature is `momentum.close_return.28d@1.0.0`.

- Inputs: canonical completed daily `DailyBar.close.amount` Decimal values.
- Required history: exactly 29 consecutive valid daily closes, including the current completed close.
- Numeric output: IEEE-754 float64 `current_close_float64 / prior_close_float64 - 1.0`.
- Unit: decimal return.
- Warm-up: first valid output at zero-based index 28.
- Missing interval: reset state; no forward fill, synthetic bar or gap bridging.
- Availability: maximum availability of the required input bars; output cannot be exposed before the current close is logically available.
- Numerical failure: non-finite or unrepresentable float64 conversion produces `NUMERICALLY_UNSTABLE`, never a zero substitute.

### 2.2 Exact direction

Stage 1 precedence requires exact Decimal comparison. To preserve that boundary while keeping the numerical feature float64, `FeatureResult` carries an optional typed `exact_sign`:

- `1`: current Decimal close is greater than the Decimal close 28 intervals earlier.
- `0`: equal.
- `-1`: current Decimal close is lower.

The feature computes `exact_sign` from the same 29 source closes. It is not inferred from the float64 result. The strategy requires a valid numeric result and a non-null exact sign; missing exact sign is an input-contract failure.

The strategy mapping is strict:

- `exact_sign == 1` → LONG.
- `exact_sign in {-1, 0}` → FLAT.
- Any invalid feature status → invalid decision, never FLAT.

## 3. Decision timing

For bar (t):

- Observation boundary: `bar_end_ns` (the exclusive UTC daily boundary).
- Decision timestamp: feature `available_at_ns`, after all required close information is available.
- Execution eligibility: first UTC daily open boundary greater than or equal to decision availability.

When availability equals bar end (the Stage 1 initial zero-lag profile), eligibility is the immediately following bar's open at the same instant. Stage 1's event phase ordering must ensure the decision is processed before a same-instant `BAR_OPEN` becomes visible. If source/model availability is later than bar end, eligibility moves forward; no past open is permitted.

The strategy never reads the next bar's open, high, low, close or volume. It emits eligibility only; it does not calculate a fill or modify accounting.

## 4. Decision result

Each evaluation produces an immutable `StrategyDecision` with:

- deterministic decision ID;
- strategy ID/version;
- instrument and venue IDs;
- decision and eligible-execution timestamps;
- optional valid `StrategySignal` (absent for invalid decisions);
- optional numeric momentum value and exact sign;
- validity status and reason;
- feature result ID and lineage reference;
- dataset ID/revision;
- strategy parameter hash and configuration hash;
- causation event ID.

A valid FLAT decision contains a valid `StrategySignal` with direction FLAT. An invalid decision contains no valid signal. The two cases must remain distinguishable in serialization, tests and reports.

## 5. Independent reference

The reference implementation accepts a sequence of Decimal closes and uses direct arithmetic/comparison only. It must not import or call the feature registry, Stage 4 RingBuffer, feature implementation or strategy implementation.

It returns explicit warm-up/invalid/valid status, Decimal reference momentum and exact LONG/FLAT direction. Differential tests compare:

1. numeric feature value against the Decimal reference converted to float64 using the Stage 4 numerical comparator;
2. exact sign against the Decimal comparison;
3. strategy direction against the independent reference direction.

## 6. Required golden cases

| Case | Input | Expected |
|---|---|---|
| Positive | (C_0=100, C_{28}=110) | (M=0.10), LONG |
| Negative | (C_0=100, C_{28}=90) | (M=-0.10), FLAT |
| Zero | (C_0=100, C_{28}=100) | (M=0), FLAT |
| Insufficient | 28 valid closes | WARMING_UP; no direction |
| Gap | one required daily interval missing | MISSING_OBSERVATION/reset; no signal |
| Invalid close | nonpositive or non-finite source price | invalid input; no signal |
| Incomplete current bar | no completed BAR_CLOSE | no strategy decision |
| Future perturbation | change observations after (t) | all feature results and decisions through (t) unchanged |

## 7. Reproducibility and isolation

- State key follows the accepted Stage 5.1 key: feature ID/version, parameter hash, instrument ID and dataset revision.
- Strategy evaluation is stateless and side-effect-free.
- Instrument and dataset revision state must not be shared.
- Feature and decision identities exclude wall-clock processing time.
- All iteration and serialization orders are canonical.
- Checkpoint restore must reject incompatible implementation/configuration/numerical identities.

## 8. Explicit non-goals

No RSI, MACD, moving-average filters, volatility filters, stop-loss, short selling, leverage, machine learning, strategy blending, portfolio accounting, order generation, execution simulation or PnL parity is included.

## 9. Release gate

Chunk 5.2 passes only after:

- 29-close warm-up and all golden cases pass;
- numeric parity and exact Decimal signal parity pass;
- invalid is never treated as FLAT;
- next-open eligibility is availability-aware and phase-correct;
- feature/strategy future-perturbation tests pass;
- state is instrument/revision isolated;
- Python 3.11–3.13 tests, strict mypy, Ruff and coverage gates pass.

Source-level legacy parity remains a documented limitation unless the original source is later supplied.
