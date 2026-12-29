# Stage 6 — Failure and Recovery Semantics

**Status:** Implementation in progress  
**Authority:** Stage 6 specification, Part IX

Failures are structured, deterministic and fail-closed. A rejected order retains its original request and reason. No rejection may partially mutate the ledger. Recovery never fabricates a price, fill, fee, mark or historical constraint.

| Failure | Detection / code | Order behavior | Ledger behavior | Recovery and audit |
|---|---|---|---|---|
| Insufficient cash | INSUFFICIENT_CASH | Scale buys proportionally before acceptance; reject any unaffordable remainder | No negative cash | Record requested/scaled/rejected residual |
| Insufficient inventory | INSUFFICIENT_INVENTORY | Reject sell | No mutation | Retain request and current quantity |
| Invalid instrument | INVALID_INSTRUMENT | Reject | No mutation | Retain instrument reference |
| Inactive instrument | INACTIVE_INSTRUMENT | Reject | No mutation | Record time-valid status |
| Unknown historical constraints | UNKNOWN_HISTORICAL_CONSTRAINTS | Reject in strict mode | No mutation | Never substitute current precision |
| Invalid quantity step | INVALID_QUANTITY_STEP | Reject | No mutation | Record exact step and quantity |
| Below minimum quantity | BELOW_MINIMUM_QUANTITY | Reject | No mutation | Preserve residual |
| Below minimum notional | BELOW_MINIMUM_NOTIONAL | Reject | No mutation | Use actual simulated fill reference |
| Missing next open | MISSING_OPEN_PRICE | Expire or mark unfilled per policy | No fill transaction | Never use prior/next close |
| Stale or wrong revision data | STALE_MARKET_DATA / REVISION_MISMATCH | Reject or expire | No mutation | Preserve dataset and metadata revision IDs |
| Invalid fill price | INVALID_REFERENCE_PRICE | Reject | No mutation | No price substitution |
| Negative/non-finite fee | INVALID_FEE | Reject fill | No mutation | Preserve cost model identity |
| Unsupported order type | UNSUPPORTED_ORDER_TYPE | Reject | No mutation | Initial model supports simulated market orders only |
| Duplicate fill, same content | DUPLICATE_FILL | Idempotent no-op | No second mutation | Record duplicate event |
| Duplicate fill, conflicting content | CONFLICTING_DUPLICATE_FILL | Integrity failure | No mutation | Preserve both payload digests |
| Cost report mismatch | COST_RECONCILIATION_FAILURE | Reject fill commit | No mutation | Compare Fill fee, report and cost terms |
| Duplicate event | DUPLICATE_EVENT | Idempotent no-op | No mutation | EventBus/OMS idempotency record |
| Conflicting event identity | CONFLICTING_EVENT | Integrity failure | No mutation | Preserve event digest mismatch |
| Invalid transition | INVALID_ORDER_TRANSITION | Reject transition | No mutation | Append rejection/audit record |
| Fill during cancel pending | CANCEL_RACE_FILL | Apply valid fill once; state becomes PARTIALLY_FILLED or FILLED | Apply once | Preserve cancel-request history |
| Late cancel acknowledgment | LATE_CANCEL_ACK | CANCELED only if leaves remain; never regress FILLED | No duplicate mutation | Record late acknowledgment |
| Stale replacement acknowledgment | STALE_REPLACE_ACK | Ignore | No mutation | Preserve replacement sequence |
| Invalid replacement quantity | INVALID_REPLACEMENT_QUANTITY | Reject replacement; retain prior state | No mutation | Preserve old leaves and request |
| Replacement after full fill | REPLACE_AFTER_FILL | Reject/record stale replacement | No mutation | Preserve all prior fills |
| Order expiration | EXPIRED_ORDER | EXPIRED | No fill mutation | Record missing/invalid boundary |
| Orphaned order | ORPHANED_ORDER | ORPHANED | No mutation | Require explicit reconciliation |
| Unknown order state | UNKNOWN_RECONCILE | UNKNOWN_RECONCILE | No mutation | Never infer acceptance/completion |
| Scheduler commit interruption | EVENT_COMMIT_FAILURE | Retry deterministically | Fill idempotency prevents double application | Check OMS and ledger fill digests |
| Snapshot/replay mismatch | SNAPSHOT_INTEGRITY_FAILURE | Halt affected replay | Do not mutate restored state | Compare schema, sequence and digests |
| Same-boundary self-cross | SELF_TRADE_PREVENTED | Deterministically reject/offset conflicting intents | No mutation from rejected intent | Record both strategy/order identities |
| Invalid valuation mark | INVALID_VALUATION | No order sizing from invalid NAV | No mutation | Strict NAV unavailable |

## Recovery policy

1. Retry only deterministic, idempotent operations with the same event/fill identity.
2. Conflicting duplicate content, ledger digest mismatch or unreconciled OMS state is an integrity failure, not a recoverable duplicate.
3. ORPHANED and UNKNOWN_RECONCILE require an explicit deterministic reconciliation event; they are not silently promoted.
4. Missing historical market data or metadata remains missing. No fallback to today's metadata, previous close, next close or fabricated volume.
5. Financial corrections use Stage 6.1 correction transactions. Historical journal records are never overwritten.
6. A failed order event cannot leave a partial financial mutation. The coordinator prevalidates the OMS transition and fill before the ledger commit.
