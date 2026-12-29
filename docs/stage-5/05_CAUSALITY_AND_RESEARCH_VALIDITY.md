# Stage 5 — Causality and Research Validity

All feature and strategy inputs are restricted to completed observations whose logical availability is no later than the decision timestamp. Stage 5.4 consumes only Stage 3 point-in-time universe metadata and immutable Stage 5 feature results. The evaluator rejects a context whose instrument, venue, quote currency, decision boundary or universe revision differs from the resolved member.

Future observations and later metadata revisions are not inputs to a historical decision. Current exchange listings are never substituted for historical PIT membership. Missing/unknown metadata yields UNKNOWN_STATUS and is excluded, not assumed active.

## Future-perturbation protocol

For each instrument decision at boundary t, recompute after changing all data and metadata strictly after t. Feature results, per-instrument decisions, universe classification and target proposal content through t must remain unchanged. Repeat with later close and volume changes; later instrument metadata revisions; future listing and delisting changes; reordered future events; and cache and dataset revision perturbations.

The test suite's future-data checks in 5.1–5.3 remain mandatory. Stage 5.4 acceptance additionally requires proposal identity invariance under future-only perturbations.
