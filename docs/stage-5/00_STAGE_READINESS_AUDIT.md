# Stage 5 — Stage 1–4 Readiness Audit

**Audit status:** COMPLETE WITH IMPLEMENTATION BLOCKERS / CONTRACT ADAPTATIONS  
**Repository:** `caelonyxx/tradingbotv2`  
**Audited base:** `main` at `0af0fdb5934a3cc92ee3edd7191d5628b9688272`  
**Stage 5 authority:** Owner-supplied Stage 5 specification in the project conversation  
**Scope:** Read-only audit of Stages 1–4 and their current implementation. No upstream implementation was changed.

## 1. Executive decision

The repository has a substantial Stage 2–4 foundation that Stage 5 can extend. The canonical domain types, immutable configuration, PIT query primitives, instrument metadata registry, deterministic event scheduler, numerical operators and checkpoint formats are present.

Stage 5 is **ready to begin 5.1 with explicit adaptations**, but the following are not already supplied and must be implemented or resolved within the authorized Stage 5 scope:

1. Feature and strategy result contracts, registries, dependency graph, orchestration, cache and lineage.
2. Typed Stage 5 event payloads. Existing feature event taxonomy entries currently use a generic entity-reference payload, not a FeatureResult payload.
3. A public reusable numerical comparison/tolerance service. Stage 4's parity is evidenced in tests and reports, but no general public comparator module is present in the current source tree.
4. A Stage 5 configuration extension and a locked SciPy dependency. NumPy is already a runtime dependency; SciPy is not.
5. A causally seeded EWMA initialization adapter for the exact Stage 5 30-return seed. Stage 4's EWMA operator supports zero-mean recurrence and snapshots, but its built-in initialization is first-observation squared, not the Stage 5 30-return mean-square seed.
6. A strategy/universe layer. No feature or strategy implementation package exists in the current source tree.
7. Historical listing/status evidence. Stage 3 explicitly does not invent historical listing or delisting dates from current exchange information; strict universe evaluation must preserve UNKNOWN rather than assume ACTIVE.

No conflict was found that requires weakening the Stage 5 mathematics. Where Stage 5 adds stricter contiguous-observation semantics, those semantics are authoritative for Stage 5 and must be implemented above the Stage 4 count-window operators.

## 2. Audit evidence and source map

The audit inspected:

- Repository `MASTER_PLAN.md`, `ARCHITECTURE.md`, `DECISIONS.md`, `pyproject.toml`, and the recursive source/test tree.
- Stage 3 PIT storage and instrument metadata implementation and specifications.
- Stage 4 event payloads, event registry/factory, scheduler, replay checkpoint contracts and stateful computation framework.
- Stage 1 quantitative and product-scope source documents retained in the project Library, including the authoritative 28-period formula, timing, allocation, annualization and data-gap requirements.
- The current default-branch source of `gedon111/python-backtest-bot-research-purposes` for legacy provenance inspection only. That repository was not modified.

Repository source locations are listed in the findings below. Stage 1 source documents are currently Library artifacts rather than repository-local `docs/stage-1/` files; their relevant binding decisions are reflected in the current repository ADRs and Stage 5 authority.

## 3. Stage 1 — quantitative baseline and architecture

| Requirement | Existing authority / evidence | Compatibility | Decision |
|---|---|---|---|
| Original 28-period momentum | Stage 1 quantitative specification and ADR-005: (C_t/C_{t-28}-1) | Compatible with Stage 5 formula | Preserve exactly; no filters or epsilon |
| LONG/FLAT threshold | Stage 1: LONG iff momentum (>0), otherwise FLAT | Compatible | Strict greater-than zero |
| Warm-up | Stage 1 requires 28 prior completed intervals | Stage 5 clarifies 29 contiguous closes | Use 29 closes; first 28 closes are WARMING_UP |
| Signal timing | Completed close only; next-bar-open eligibility | Compatible with Stage 4 BAR_CLOSE availability | Decision after the close is logically available; execution boundary is next daily open |
| Legacy execution | Stage 1 labels previous-close reference as a legacy approximation and records unresolved source assumptions | Stage 5 excludes accounting/performance parity | Preserve formula and signal parity in 5.2; do not implement legacy PnL in Stage 5 |
| Allocation | Equal weight across positive signals, otherwise cash | Compatible | Reuse the Stage 1 policy; Stage 5 proposal remains distinct from actual inventory |
| Currency and exposure | USDT account, long-only, unleveraged, gross exposure ≤ 1 | Compatible | Enforce USDT quote compatibility and nonnegative weights |
| Annualization | 365.25 daily periods | Compatible | Apply only to annualized realized volatility; base RV remains daily |
| Missing observations | No forward-fill, no fabricated bars, no momentum across undocumented gaps | Stage 5 specifies contiguous reset semantics | Stage 5 strict contiguous policy governs |
| Survivorship | Historical eligibility must be point-in-time; current pair lists are not historical universe evidence | Stage 3 has explicit evidence limitations | Unknown historical status is not ACTIVE; completeness policy must surface it |

### Legacy implementation provenance limitation

The current default branch of `gedon111/python-backtest-bot-research-purposes` was inspected read-only. Its `research_analysis.py` identifies its canonical research pipeline as a BTC/USDT 4-hour MACD + KDJ + ATR + SMC Order Block strategy, not the 28-period daily LONG/FLAT strategy. Therefore that file is not a valid source-level golden implementation for this Stage 5 baseline.

The Stage 1 mathematical definition is authoritative and sufficient to verify the formula and signal contract. The exact original legacy source revision and matching input/output fixtures remain unverified; this is not a reason to alter the Stage 5 formula. Stage 5.2 must report mathematical and signal parity against an independent direct reference and the Stage 1 definition. Stage 6 legacy accounting parity must not be claimed until the correct legacy source and fixtures are identified.

## 4. Stage 2 — domain, configuration, serialization and errors

| Contract | Existing implementation | Compatibility / gap | Decision |
|---|---|---|---|
| InstrumentId, VenueId, StrategyId, DatasetId, DatasetRevisionId, RunId, EventId | `domain/identifiers.py` | Present | Reuse; do not create parallel identifier classes |
| TimestampNs | `domain/primitives.py` | Nonnegative integer UTC epoch nanoseconds | Reuse |
| Decimal-compatible financial values | `Price`, `Quantity`, `Money`, `PortfolioWeight`, `Currency` | Present; PortfolioWeight permits [-1, 1] | Reuse exact domain values at financial boundaries |
| TargetWeight / TargetPortfolio | `domain/signals.py` | Existing `TargetPortfolio` has a coarse valid flag and does not carry Stage 5 proposal lineage/completeness fields | Add a distinct immutable proposal contract; do not misrepresent a proposal as actual holdings |
| StrategySignal | `domain/signals.py` | Existing valid bool and optional Decimal signal value cannot represent all Stage 5 validity states | Stage 5 StrategyDecision must carry explicit validity enum/reason; preserve existing type |
| Immutable config | `config/models.py` Pydantic frozen models | Present | Extend AppConfig; no second loader |
| Canonical config hash | `config/hashing.py` SHA-256 canonical serialization | Present for AppConfig | Use Stage 2 canonical serialization and SHA-256 for Stage 5 parameter/config identity |
| Serialization | `infrastructure/serialization.py` | Canonical JSON boundary exists | Reuse; define explicit typed Stage 5 codecs |
| Error hierarchy | `engine/errors.py`, `infrastructure/errors.py` | Existing structured errors | Extend the owning hierarchy with Stage 5 error codes; avoid generic exceptions for expected failures |

No `FeatureId`, `FeatureResult`, `FeatureMetadata`, `StrategyDecision`, `FeatureContext`, `StrategyContext` or `TargetPortfolioProposal` is currently present. These are Stage 5 additions, not replacements for Stage 2 primitives.

## 5. Stage 3 — canonical market data, PIT and universe evidence

| Contract | Existing implementation | Compatibility / gap | Decision |
|---|---|---|---|
| Canonical daily bar | `domain/market_data.py:DailyBar` | Typed OHLC, base volume, optional quote volume, interval and source provenance | Consume DailyBar; do not define a second OHLCV record |
| Time semantics | DailyBar has bar_start_ns, exclusive bar_end_ns and available_at_ns | Compatible with Stage 5; `as_of_ingest_ns` is a compatibility property | Use bar_end_ns as observation boundary and available_at_ns as logical availability |
| Quote volume | DailyBar.quote_volume is optional | F10/F11–F13 require it | Missing quote volume is INVALID_INPUT / unavailable; never substitute base volume |
| Dataset identity | DatasetId and DatasetRevisionId; immutable DatasetManifest/catalog | Present | Pin dataset and revision in every run/context/result |
| Strict PIT | `PointInTimeSelector` and `MarketDataQueryService.strict_pit` | Filters knowledge time and snapshot cutoff before revision selection | Use strict PIT for decision-time queries |
| Snapshot query | `MarketDataQueryService.snapshot` reads a pinned revision | Reproducible snapshot is not automatically strict historical PIT | Do not label snapshot-only reads strict PIT |
| Metadata identity | `InstrumentRegistry`, `InstrumentMetadataRecord`, `lookup_metadata_as_of` | PIT-aware valid/knowledge/as-of-ingest lookup exists | Reuse exact registry APIs and retain lookup status |
| Historical listing/status | Stage 3 metadata spec explicitly refuses to backdate current exchangeInfo and does not fabricate historical listing/delisting | Historical coverage may be unavailable | Preserve UNKNOWN/NO_VALID_RECORD; do not infer ACTIVE from present-day listing |
| Status vocabulary | Stage 2 InstrumentStatus: ACTIVE, INACTIVE, HALTED, DELISTED, UNKNOWN | Stage 5 requires NOT_YET_LISTED, SUSPENDED, UNKNOWN_STATUS and quote incompatibility too | Add Stage 5 universe eligibility classification without silently redefining Stage 2 enum |
| Quality reports | Stage 3 quality package provides anomaly, validation, acceptance and report types | Must be consulted alongside bar records | Feature engine accepts only Stage 3-accepted observations; quality evidence travels with run lineage |

### Data access boundary

Stage 4 `BAR_CLOSE` events contain a `MarketDataReferencePayload` (dataset/revision/instrument/source-record references), not an embedded DailyBar. The event factory requires a pinned revision and uses DailyBar.as_of_ingest_ns for event availability. Feature orchestration must resolve the referenced canonical record through an injected, typed Stage 3 query interface. Strategies must never open CSVs, Parquet paths or storage directories directly.

## 6. Stage 4 — events, scheduler, numerical operators and snapshots

| Contract | Existing implementation | Compatibility / gap | Decision |
|---|---|---|---|
| BAR_CLOSE event | `engine/events/factory.py:bar_close_event` | Uses Stage 3 logical availability, deterministic identity and pinned dataset revision | Consume only completed BAR_CLOSE |
| Event identity/idempotency | Event IDs and content digests; scheduler/bus idempotency | Present | Use source event ID and feature/decision causation references; duplicate application must not update state twice |
| Event ordering | Deterministic serial scheduler and explicit barrier/watermark rules | Present | Preserve single-owner state mutation and deterministic ordering |
| Feature event types | EventType already includes FEATURE_UPDATED and FEATURE_INVALIDATED | Registry currently binds these to generic EntityReferencePayload, not full feature payload contracts | Add explicit Stage 5 typed payload schemas/producer definitions; do not reuse generic reference as a substitute |
| RingBuffer | `computation/buffers/ring_buffer.py` | float64, O(1) append, chronological values, timestamped snapshots | Reuse |
| Rolling mean | `RollingMean` | Count-based; compensated update and deterministic rebase | Reuse for count windows |
| Rolling variance | `RollingVariance` | Count-based, ddof 0/1, reversible Welford and rebase | Reuse with ddof=1 for specified realized volatility |
| Rolling quantile | `RollingQuantile` | Exact sorted bounded window; linear interpolation (h=(n-1)q) | Reuse for exact median and regime threshold |
| Rolling extrema | `RollingMinMax` | Count-window extrema | Reuse for rolling high |
| EWMA variance | `EWMAVariance` | Zero-mean recurrence exists; first accepted observation seeds (r_0^2) | Add explicit Stage 5 30-return seed adapter: use Stage 4 RollingMean over the first 30 (r^2), then initialize EWMA with (sqrt{h_{30}}) as the first synthetic seed observation; continue with actual returns only after the seed |
| EMA | `ExponentialMovingAverage` | Existing operator | Reuse if required by later authorized features; not needed for current F01–F18 beyond listed features |
| Operator snapshots | `OperatorSnapshot`, `OperatorRegistry` | Versioned SHA-256 parameters/state; explicit typed restoration | Compose into Stage 5 feature snapshots with instrument/dataset/feature identity |
| Numerical comparator | Stage 4.5 test/report evidence exists; no general comparator module in current source tree | Stage 5 asks for a reusable comparator | Create a shared public comparator/tolerance contract only after checking Stage 4.5 test helpers; avoid copying operator math |
| Time windows | Stage 4 documents count windows; time-duration execution is not implemented | Stage 5 uses consecutive daily observation-count windows | Enforce daily contiguity in Stage 5 orchestration, not by pretending the operator's count window is a calendar window |
| Checkpoint | Typed checkpoint manifest and state snapshot bundle | Component schema versions and dataset revision refs are supported | Register Stage 5 feature state as an explicit checkpoint component; no pickle/dynamic imports |

### EWMA seed clarification

The Stage 5 initialization is (h_{30}=mean(r_1^2,ldots,r_{30}^2)), followed by the specified recurrence for later returns. Stage 4's zero-mean EWMA operator can be reused without modifying its semantics by seeding it with (sqrt{h_{30}}) at the 30th return timestamp (which makes its first stored variance equal (h_{30})); subsequent actual returns begin at the next observation. The adapter must preserve the original 30 actual returns for independent verification and must not count the synthetic seed as an additional market observation.

## 7. Dependency and CI audit

| Item | Current state | Stage 5 action |
|---|---|---|
| Python | `requires-python = >=3.11,<3.14` | Preserve 3.11, 3.12 and 3.13 matrix |
| NumPy | Runtime dependency `numpy>=1.26,<2.4` | Reuse float64 policy |
| SciPy | Not in pyproject runtime dependencies or current lock as an explicit project dependency | 5.1 does not need SciPy; add it in 5.3 only with a successfully regenerated lock. The refresh workflow resolved the dependency but could not push the lock commit, so Actions write-token permissions remain an operational blocker |
| Pydantic / YAML | Present | Extend existing typed configuration and loader |
| Hypothesis / pytest / Ruff / mypy / coverage | Present in dev extras and CI | Reuse; keep strict typing and CI matrix |
| CI | `.github/workflows/ci.yml`; latest main workflow run for `0af0fdb` completed successfully | Main baseline is green; each Stage 5 branch/PR must pass all required jobs |

The latest observed main workflow run `52416052566` for `0af0fdb5934a3cc92ee3edd7191d5628b9688272` completed with conclusion SUCCESS. This closes the Stage 4 post-merge CI uncertainty recorded in the prior Stage 4 documentation. Stage 4 remains subject to its documented scope limitations, not a CI failure.

## 8. Stage 5 design decisions required before or during 5.1

1. **Feature state key:** exactly `(feature_id, feature_version, parameter_hash, instrument_id, dataset_revision_id)`, with venue/interval included in feature context and validated compatibility.
2. **Daily contiguity:** Stage 5 validates expected UTC daily interval adjacency before updating count-window operators. A gap resets affected feature state; the operator's generic count semantics are not changed.
3. **Feature output availability:** output availability is the maximum logical availability of all required inputs; processing time remains separately recorded.
4. **Event payloads:** typed FeatureResult and invalidation reference payloads are registered explicitly under Stage 5 schema versions; existing Stage 4 event taxonomy values remain stable.
5. **Cache identity:** include every Stage 5-required identity plus dependency lineage digest and numerical policy version; cache cannot bypass PIT or validity checks.
6. **Snapshot composition:** Stage 5 snapshot includes feature metadata/version, instrument, dataset revision, parameter hash, last event/observation, validity, operator snapshot and digest.
7. **No automatic registration:** feature/strategy registries remain explicit; importing a module has no registration side effects.
8. **Proposal boundary:** Stage 5 emits immutable target proposals and never writes portfolio snapshots, cash, positions, orders or fills.
9. **Unknown historical universe:** STRICT_ALL_ELIGIBLE must fail closed when required historical eligibility is unknown; VALID_SUBSET may exclude only under explicit opt-in and must record the reason.
10. **Numerical tolerance:** preserve the Stage 4 baseline (10^{-12}) relative target with an explicit absolute tolerance near zero and feature-specific exceptions only when independently justified.

## 9. Chunk readiness matrix

| Chunk | Readiness | Blocking dependency / work |
|---|---|---|
| 5.1 Feature registry and execution framework | ACCEPTED | PR #17 merged; post-merge main CI passed on Python 3.11–3.13; SciPy intentionally deferred to the numerical-reference chunk |
| 5.2 28-day momentum migration | DEPENDS ON 5.1 | No Stage 5 strategy implementation exists; correct legacy source revision not identified for source-level regression |
| 5.3 Feature library | DEPENDS ON 5.1 | Implement formulas/references and explicit EWMA seed adapter; quote-volume availability is data-dependent |
| 5.4 Multi-instrument engine | DEPENDS ON 5.1–5.3 | Historical universe evidence is incomplete for some instruments; implement explicit UNKNOWN handling and both completeness policies |

## 10. Unresolved limitations and required disclosures

- The exact legacy source revision for the 28-period strategy was not identified in the inspected legacy repository. Formula and signal semantics remain unambiguous in the authoritative Stage 1 specification.
- Stage 3 does not guarantee historical listing/delisting/status coverage or historical instrument constraints. Stage 5 cannot claim survivorship-free coverage beyond available PIT evidence.
- Quote volume is optional in the canonical DailyBar schema. Volume features must return explicit invalid/unavailable states when it is absent.
- Stage 4 operator windows count accepted observations, not calendar days. Stage 5 must validate contiguity before operator updates.
- Stage 4's generic event registry needs explicit Stage 5 payload/schema additions.
- SciPy must be added and locked to satisfy the Stage 5 numerical-library mandate.
- Stage 5 does not validate profitability. Feature correctness and deterministic proposal generation are not evidence of predictive alpha.

## 11. Readiness decision

**5.1: ACCEPTED.** PR #17 merged as `93ead35c2552ca16ded5ac4293512189934da08f`; post-merge main CI run `52423010642` passed on Python 3.11–3.13. The feature registry, dependency graph, typed parameters/context/results, validity propagation, cache, lineage, snapshots, strict-PIT BAR_CLOSE adapter and typed derived events are implemented. Validation: 667 tests; Stage 5 feature framework 98.74%, Stage 4 computation 96.75%, event engine 99.87%, scheduler 97.84%, replay 97.74%; Ruff and strict mypy passed. D-037 records the behavior-preserving Stage 4 rolling-covariance stability fix discovered during integration; the mathematical formula and tolerances are unchanged.

**5.2: NEXT.** Begin with a read-only audit of the original legacy 28-period momentum implementation and verify Stage 1–4 contracts before migration. **5.3–5.4: SEQUENCED, NOT YET RELEASE-READY.** Proceed in order after their prerequisites pass.

**Stage 6: NOT AUTHORIZED / NOT STARTED.**



## 10. Stage 5.2 source and contract audit

### 10.1 Original strategy source

The Stage 1 quantitative specification is available and authoritative for the reference strategy:

- (M_{i,t}=C_{i,t}/C_{i,t-28}-1).
- Valid only with 29 validated consecutive daily bars for the same instrument.
- Signal is LONG iff the current Decimal close is strictly greater than the Decimal close 28 intervals earlier; otherwise valid FLAT.
- Invalid is distinct from FLAT.
- Decision is after close availability; default execution eligibility is the next open, with the Stage 1 same-instant event-ordering rule.
- The baseline has no filters, leverage or short selling.

A source-code implementation of this 28-day strategy was not located. Stage 1's own completion report records LIM-01: no legacy source was supplied, and legacy execution assumptions remain provisional. The protected `gedon111/python-backtest-bot-research-purposes` repository was inspected read-only; it contains a separate MACD/KDJ/ATR/order-block research system, not this 28-day close-momentum baseline. The current `caelonyxx/tradingbotv2` repository is the renamed `newolimapo89-blip/dont-mind` repository and its accepted Stage 1–4 code contains no prior strategy implementation.

**Decision for 5.2:** use the Stage 1 quantitative specification as the authoritative mathematical and signal reference. Implement independent Decimal reference calculations and golden signal tests. Do not claim source-code parity with an unavailable legacy implementation. Legacy accounting/performance parity remains excluded from Stage 5 and belongs to Stage 6; source-level comparison can be added if the original source is later supplied.

### 10.2 Precedence findings

| ID | Earlier contract | Stage 5 wording | Resolution / affected chunk |
|---|---|---|---|
| CONFLICT-52-01 | Stage 1 §2 requires the signal comparison to use exact Decimal source closes. | Stage 5 §6.3 describes a float64 momentum threshold. | The numeric feature remains float64, but it carries an exact Decimal-derived sign; the strategy uses that sign. Stage 1 precedence. Applies to 5.2 and the shared 5.3 28D feature. |
| CONFLICT-52-02 | Stage 1 §4 executes at the next open after decision availability; the initial zero-publication-lag profile makes this the same instant as bar end. | Stage 5 §6.4 names the next daily boundary. | Eligibility is the first UTC daily open boundary at or after logical decision availability. If availability is later than the immediate next open, do not backdate eligibility. Applies to 5.2 and 5.4. |
| CONFLICT-54-01 | Stage 1 §3 assigns zero target weight to an invalid signal while valid LONG signals remain eligible for equal-weight allocation. | Stage 5 §8.6 makes STRICT_ALL_ELIGIBLE the default and invalidates the whole proposal if any eligible instrument is invalid. | Unresolved policy conflict. Stage 5.4 implementation is blocked pending owner resolution or an explicit Stage 1 ADR. |
| CONFLICT-54-02 | Stage 1 §3 rounds each weight down to (10^{-12}), guaranteeing total exposure no greater than one. | Stage 5 §8.10 specifies ROUND_HALF_EVEN plus a residual adjustment to make the sum exact. | Stage 1 precedence: use ROUND_DOWN at (10^{-12}); do not assign a residual that increases a rounded-down weight. Applies to 5.4. |

### 10.3 Reusable domain and infrastructure contracts

- Reuse Stage 2 `StrategyId`, `StrategySignal`, `TargetWeight`, `TargetPortfolio`, `PortfolioWeight`, `TimestampNs`, `Price`, `Currency`, `DatasetId`, `DatasetRevisionId` and `RunId`.
- Reuse Stage 3 `DailyBar.close.amount` as Decimal, pinned `DatasetManifest` revisions, `MarketDataQueryService`, `PointInTimeSelector` and point-in-time instrument metadata. Do not add another OHLCV or instrument model.
- Reuse Stage 4 `BAR_CLOSE`, deterministic event ordering, scheduler barriers, `RingBuffer`, operator snapshots and numerical parity comparator.
- Strategy code receives immutable contexts and feature results only; it must not query storage or read files.
- The Stage 2 `StrategySignal` and `TargetPortfolio` models are immutable outputs, not portfolio accounting.

### 10.4 Readiness decision

**5.2: READY TO IMPLEMENT AGAINST STAGE 1 MATHEMATICS.** Source-level legacy parity is unavailable and will be stated as a limitation; mathematical and signal parity against the Stage 1 specification are mandatory.

**5.3: SEQUENCED AFTER 5.2.** The 28D feature produced in 5.2 is the shared implementation; 5.3 must not recalculate it for the baseline strategy.

**5.4: BLOCKED ON CONFLICT-54-01.** Do not implement the default completeness policy until the project owner resolves the Stage 1 versus Stage 5 conflict. Weight precision follows Stage 1 unless a later accepted ADR changes it.


## 12. Post-audit owner decision — D-042 resolved (2026-12-29)

The readiness audit above records the state before the owner resolved D-042. The owner explicitly
approved Option 1: preserve the accepted Stage 1 invalid-instrument allocation behavior. Stage 5.4
is authorized. The accepted decision is recorded in `DECISIONS.md` under D-042 and the executable
contract is documented in `10_MULTI_INSTRUMENT_CONTRACT.md`.

The completeness-policy distinction is now explicit: `STRICT_ALL_ELIGIBLE` fails closed only
when historical universe membership cannot be established; it does not invalidate a proposal
because one instrument has invalid or missing strategy data. Such failures are isolated to that
instrument, excluded with a reason, and assigned zero weight. Valid LONG instruments continue
with equal weights. No proposal is emitted when no valid LONG instrument exists.

This addendum supersedes the pre-decision D-042 blocker statements above. It does not alter the
historical audit findings, Stage 1 implementation, or any acceptance gate. Stage 5.4 remains
release-gated pending complete regression and Python 3.11/3.12/3.13 CI validation.


## 8. Post-audit Stage 5.4 authorization

The owner resolved the Stage 5 §8.6 versus Stage 1 invalid-instrument precedence conflict through accepted ADR D-042 on 2026-12-29. Stage 5.4 is authorized. Invalid/missing strategy data is handled per instrument and cannot invalidate otherwise valid instruments. STRICT_ALL_ELIGIBLE is retained only for unknown historical universe membership; VALID_SUBSET is an explicit opt-in. Implementation and validation evidence are tracked in 09_IMPLEMENTATION_TRACEABILITY.md and 10_MULTI_INSTRUMENT_CONTRACT.md. This addendum does not change the read-only nature of the Stage 1–4 audit.


## 13. Final Stage 5 release audit — ACCEPTED (2026-12-29)

The post-implementation audit supersedes the pre-implementation readiness and pre-D-042 blocker statuses above. All four Stage 5 chunks are accepted. Stage 5.4 merged as PR #21 (merge commit `52ce941a9a399de5b9f5404ac0a40f99706ad99e`). The post-merge main workflow run `52441966481` completed successfully; its Python 3.11, 3.12 and 3.13 jobs all passed the full test suite, Stage 5 feature and multi-instrument coverage gates, Stage 4 event-engine/scheduler/replay/computation coverage gates, Ruff lint, Ruff format and strict mypy.

The final release decision is **COMPLETE WITH DOCUMENTED LIMITATIONS**. Remaining limitations are research-data/source limitations, not failed Stage 5 acceptance gates: (1) the exact original legacy 28-day strategy source revision remains unavailable, so no source-code or legacy accounting parity is claimed; (2) historical listing/status/constraint evidence is incomplete for some instruments, and the system preserves UNKNOWN rather than fabricating eligibility; (3) optional quote volume can make volume features explicitly unavailable; (4) Stage 5 validates feature/decision/proposal correctness, not profitability or predictive alpha. SciPy is present in the project runtime dependency set and lockfile. Stage 1 implementation and accepted tests were not modified to resolve D-042.

The Stage 5 release boundary remains intact: proposals are immutable research outputs only; Stage 5 does not create holdings, cash balances, orders, fills, execution simulation or live trading. Stage 6 remains not started. Its authoritative specification, chunk breakdown and acceptance criteria must be established before implementation; no Stage 6 scope is inferred by this audit.
