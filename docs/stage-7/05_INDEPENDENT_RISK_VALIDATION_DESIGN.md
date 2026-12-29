# Stage 7.3 — Independent Risk Validation and Decision Design

**Project:** Momentum Research Lab / TradingBotV2  
**Chunk:** 7.3 — Independent Risk Validation and Decision  
**Branch:** `stage-7/chunk-7.3-independent-risk-validation`  
**Status:** IMPLEMENTED AND ACCEPTED — see [06_CHUNK_7_3_ACCEPTANCE_REPORT.md](06_CHUNK_7_3_ACCEPTANCE_REPORT.md).

## 1. Ownership and non-negotiable boundaries

Stage 7.3 is a separate validation boundary after the Stage 7.2 optimizer. It must not trust Stage 7.2's reported risk metrics, objective, cost estimate, turnover or constraint report without independent recomputation.

Stage 7.3 will:
- consume the immutable Stage 7.2 `OptimizationProblem` and `OptimizationResult`;
- independently recompute the risk vector from the immutable covariance input and target weights;
- independently recompute expected return, candidate transition cost, turnover and mean-variance objective;
- independently re-evaluate the full Stage 7.1 constraint set;
- compare the recomputed values and report with the submitted Stage 7.2 result;
- emit a separate immutable risk-validation decision with explicit approval, rejection or indeterminate status and diagnostic lineage.

Stage 7.3 will not:
- change portfolio weights or repair an optimizer result;
- silently relax, reinterpret or omit a Stage 7.1 rule;
- use Stage 7.2 risk-calculation helper functions as its independent numerical implementation;
- submit orders, create intents, mutate cash/inventory, alter fills or write to the Stage 6 ledger;
- infer expected returns from historical momentum;
- add unstated economic risk limits or default thresholds.

## 2. Risk decision semantics

The accepted Stage 7.1/7.2 contracts define hard portfolio constraints and the quantities to be reported, but do not define additional business-level risk limits such as a maximum annualized volatility, maximum component risk contribution or VaR/CVaR threshold. Stage 7.3 therefore will not invent such limits.

The independent decision is a validation decision:
- `APPROVED`: all required source inputs are present and causal; independently recomputed risk/return/cost/turnover/objective metrics reconcile within configured numerical tolerances; the solver vector maps to the target weights; and an independent Stage 7.1 evaluation is satisfied.
- `REJECTED`: explicit evidence proves the optimizer result is inconsistent, violates eligibility or a hard constraint, or fails numerical reconciliation.
- `INDETERMINATE`: required inputs or independent calculations are unavailable or fail in a way that prevents a defensible decision.

This decision validates the integrity and constraint-safety of the proposed allocation. It is not a substitute for a separately approved economic risk-limit policy. If additional risk limits are later required, they must be supplied as explicit immutable policy inputs with their own units, provenance and acceptance tests.

## 3. Independent calculations

For covariance instrument order `I`, Stage 7.3 constructs the target vector directly from the full immutable target-weight tuple and selects the covariance-aligned entries. It does not trust the Stage 7.2 solver vector as the source of target weights.

It independently computes:
- per-period expected return from the validated `AlphaEstimate` records and target weights;
- portfolio variance (w^T\Sigma w) and volatility;
- marginal risk contributions ((\Sigma w)_i/\sigma_p) when volatility is non-degenerate;
- component risk contributions (w_i(\Sigma w)_i/\sigma_p) and their reconciliation to total volatility;
- annualized volatility only when the covariance input contains an explicit periods-per-year factor;
- candidate transition cost from the accepted Stage 6.3 cost model;
- configured turnover from the full target/current weight maps;
- the configured mean-variance objective from the same immutable inputs.

Numerical handling is scale-aware. Materially negative variance, non-finite arrays, dimension/order mismatch or failed contribution reconciliation produce a non-approval decision. Degenerate zero-volatility cases retain explicitly undefined marginal/component contributions.

## 4. Independent Stage 7.1 re-evaluation

Stage 7.3 constructs a fresh `ConstraintEvaluationInput` using:
- the immutable problem snapshot and decision timestamp;
- the proposed full-universe target weights;
- the current portfolio weights;
- Stage 5 eligibility states;
- NAV and available cash;
- timestamped liquidity capacities;
- the independently recomputed Stage 6.3 transition-cost estimate.

It runs `PortfolioConstraintEvaluator` again and requires `SATISFIED`. The independently produced report must reconcile with the Stage 7.2 report. Invalid and FLAT instruments must remain at zero target weight; valid LONG instruments remain independently eligible under Stage 1 / ADR D-042 precedence.

## 5. Immutable decision record and reproducibility

The validation record will be content-addressed and retain:
- Stage 7.2 optimization ID and input snapshot ID;
- portfolio ID and decision timestamp;
- risk-validation configuration hash and numerical-policy version;
- independent risk metrics and reconciliation diagnostics;
- independent expected-return, cost, turnover and objective values;
- independent Stage 7.1 constraint report;
- decision, failure codes and deterministic diagnostics;
- Python, NumPy and implementation identities.

A validation report is append-only output. It never mutates or rewrites the source optimization result.

## 6. Validation plan

1. Independent numerical reference tests that do not call Stage 7.2 risk helpers.
2. Property tests for covariance/weight scaling, contribution reconciliation and zero-volatility behavior.
3. Adversarial tampering tests for result IDs, weights, risk metrics, expected return, cost, turnover, objective and constraint report.
4. Eligibility-precedence tests for invalid and FLAT instruments.
5. Stage 6.3 cost recomputation and unavailable-cost failure tests.
6. Full integration tests from an immutable Stage 7.2 problem/result pair to a separate Stage 7.3 decision.
7. Python 3.11–3.13 full regression, Stage 4–6 coverage gates, Ruff lint/format and strict mypy.

Stage 8 remains deferred until all Stage 7 chunks and combined Stage 7 acceptance pass.
