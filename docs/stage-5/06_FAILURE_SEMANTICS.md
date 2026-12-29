# Stage 5 — Failure Semantics

| Failure | Detection | Severity | Recovery / result |
|---|---|---|---|
| Universe revision mismatch | Batch revision differs from snapshot | ERROR | Reject batch; no proposal |
| Missing PIT metadata | Stage 3 lookup not FOUND | INSTRUMENT INVALID/UNKNOWN | UNKNOWN_STATUS; exclude with reason |
| Unknown instrument status | PIT status is UNKNOWN | INSTRUMENT INVALID/INELIGIBLE | Exclude; never assume active |
| Not yet listed | PIT listing boundary is after decision | INFO | Exclude as NOT_YET_LISTED |
| Suspended instrument | PIT status INACTIVE/HALTED | WARNING | Exclude as SUSPENDED |
| Delisted instrument | PIT delisting boundary applies | INFO | Exclude as DELISTED |
| Incompatible quote currency | Identity quote differs from USDT | ERROR | Exclude as INCOMPATIBLE_QUOTE_CURRENCY |
| Missing strategy context | Eligible member has no context | INSTRUMENT INVALID | Zero weight; continue other instruments |
| Context mismatch | Context identity/time/revision mismatch | INSTRUMENT INVALID | Zero weight; continue |
| Strategy validation failure | Declared StrategyValidationError | INSTRUMENT INVALID | Preserve reason; continue |
| Invalid feature / decision | Decision validity is not VALID | INSTRUMENT INVALID | Zero weight; never map to FLAT |
| Duplicate evaluation | Repeated InstrumentId | ERROR | Reject batch |
| Missing evaluation | Evaluations do not cover configured universe | ERROR | Reject proposal |
| Negative target weight | Proposal validation | FATAL | Reject proposal |
| Gross exposure > 1 | Proposal validation | FATAL | Reject proposal |
| Weight residual mismatch | Exact Decimal sum check | FATAL | Reject proposal |
| No eligible instruments | No ACTIVE configured member | INFO | NO_ELIGIBLE_INSTRUMENTS; no proposal |
| All eligible invalid | No valid decisions and invalids present | WARNING | No proposal; reasons retained in batch/report |
| No valid LONG | No LONG decision (including all-FLAT) | INFO | NO_VALID_LONG_SIGNALS; no proposal |
| Serialization/digest mismatch | Canonical digest mismatch | FATAL | Reject proposal |

Instrument-level data failures do not invalidate otherwise valid instruments. Structural identity mismatches in the evaluation batch and proposal-level exposure violations fail the portfolio build closed.
