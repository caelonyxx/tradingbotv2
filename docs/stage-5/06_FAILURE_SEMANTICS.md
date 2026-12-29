# Stage 5 — Failure Semantics

| Failure | Detection | Result | Recovery |
|---|---|---|---|
| Feature registration conflict | Duplicate ID/version | Registration rejected | Correct registry definition |
| Missing dependency or cycle | Graph construction | Graph rejected | Register dependency or remove cycle |
| Invalid parameters | Typed schema validation | Registration rejected | Correct parameters |
| Insufficient warm-up | Required history not accumulated | WARMING_UP, no value | Continue contiguous history |
| Missing daily observation | Nonconsecutive daily timestamp | MISSING_OBSERVATION, state reset | Restart warm-up |
| Missing or invalid price/volume | Canonical field validation | INVALID_INPUT, state reset | Await valid observations |
| Float64 conversion failure | Nonfinite or nonpositive converted value | NUMERICALLY_UNSTABLE | Reject affected window |
| Operator overflow or invalid result | Stage 4 operator status | NUMERICALLY_UNSTABLE | Reset operator state |
| Zero volume reference deviation | Sample deviation equals zero | NUMERICALLY_UNSTABLE | Rebuild prior reference window |
| Invalid dependency | Dependency validity is not VALID | Propagate WARMING_UP / MISSING_OBSERVATION / STALE_INPUT / NUMERICALLY_UNSTABLE where applicable; otherwise DEPENDENCY_INVALID | Restore valid dependency history |
| Snapshot mismatch | Schema, operator, window, feature or revision mismatch | Restore rejected | Recompute from a compatible checkpoint |
| Cache identity mismatch | Key fields or lineage differ | Cache miss | Recompute |
| Duplicate event | Event ID already processed | Idempotent no-op / existing result | No replay mutation |
| Future observation | Observation or availability exceeds decision boundary | Processing rejected | Rebuild PIT query |
| Strategy input mismatch | Wrong feature, version, instrument or dataset | Decision rejected | Supply aligned feature result |
| Invalid strategy decision | Invalid feature or parameter identity | No LONG/FLAT direction | Wait for valid inputs |
| Proposal exposure violation | Negative weight or gross exposure > 1 | Proposal rejected | Rebuild deterministic targets |
| Serialization failure | Canonical schema validation fails | No persisted artifact | Correct schema and retry |

All failures are structured and attributable to the owning feature, strategy or orchestration subsystem. Invalid computations never publish substitute numeric values.
