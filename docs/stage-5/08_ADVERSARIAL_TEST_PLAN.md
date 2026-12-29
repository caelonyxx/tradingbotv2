# Stage 5 — Adversarial Test Plan

Stage 5.4 adds the following mandatory adversarial cases:

1. One invalid instrument among valid LONG instruments: valid LONGs continue; invalid instrument weight is exactly zero.
2. One missing feature among valid instruments: missing-feature instrument is invalid and excluded, not converted to FLAT.
3. Multiple invalid instruments: all reasons retained independently.
4. All eligible instruments invalid: no proposal.
5. All valid instruments FLAT: no proposal.
6. No ACTIVE configured instruments: NO_ELIGIBLE_INSTRUMENTS.
7. Unknown PIT status: excluded; never assumed ACTIVE.
8. Future listing metadata: NOT_YET_LISTED at earlier decision boundaries.
9. Future delisting metadata: does not alter earlier membership.
10. Non-USDT quote: INCOMPATIBLE_QUOTE_CURRENCY and zero target.
11. Shuffle evaluation order: same weights and proposal digest.
12. Shuffle configured instrument input order: same canonical universe and digest.
13. Decimal division residual: exact sum equals Decimal(1).
14. Duplicate/missing instrument evaluations: reject proposal construction.
15. Corrupt decision instrument identity: reject evaluation.
16. Future-only data perturbation: historical proposal digest unchanged.
17. Stage 1 regression: original tests and implementation remain unchanged.

No tolerance is applied to financial weights: Decimal equality is exact.
