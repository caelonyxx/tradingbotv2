# Stage 2.2 — Typed Configuration Framework

## Scope and status

Chunk 2.2 supplies immutable Pydantic v2 models, safe YAML loading, deterministic merge precedence, a restricted environment override allowlist, path resolution without directory creation, and SHA-256 configuration hashes. It does not load data, initialize logging, create directories, or start application services.

## Configuration sections

- `application`: application identity, environment (`development`, `testing`, `research`) and schema version 1.
- `paths`: project, data, dataset, experiment, log and cache roots.
- `logging`: level, format, output and redaction/timestamp/run-id flags; UTC is fixed.
- `reproducibility`: optional bounded 32-bit unsigned seed (required in a manifest when stochastic components use it), deterministic-mode declaration, SHA-256 and software-version capture.
- `market_data`: Binance Spot, daily UTC bars and USDT account convention.
- `strategy`: stable strategy identity, version, generic JSON parameters, canonical instrument identifiers and decision interval.
- `portfolio`: positive USDT capital, equal-weight-active allocation, long-only/unleveraged exposure limits.
- `execution`: next-bar-open by default; explicit Decimal bps assumptions; no explicit spread in the OHLCV-only model; no funding for spot.
- `validation`: 365.25 annualization days and explicit walk-forward/purge/embargo/data/leakage switches.

The baseline profile names its cost assumptions `illustrative_v1` (10 bps commission, 5 bps slippage, 0 bps explicit spread). These are research assumptions from Stage 1, not a claim about Binance's current fee schedule. Values are represented as Decimal and float inputs are rejected.

## Defaults and non-default assumptions

Defaults are constrained by Stage 1's initial operating profile: Binance Spot, daily UTC bars, USDT, 28-period LONG/FLAT momentum, equal-weight active allocation, initial capital 10,000, next-bar-open execution, long-only and unleveraged. The initial configuration marks missing observations as `INVALIDATE_WINDOW` (no fabricated/forward-filled bars) and duplicate observations as `FAIL`. These are conservative explicit policy choices; they do not implement ingestion or PIT selection.

Walk-forward, purge and embargo are disabled in the base profile because they are experiment-validation switches, not implicit execution behavior; strict data validation and leakage tests are enabled. Purge or embargo cannot be enabled unless walk-forward validation is enabled.

## Merge precedence

Lowest to highest:

1. Pydantic model defaults.
2. Base YAML.
3. Optional profile YAML.
4. Approved `MRL_...` environment variables.
5. Explicit programmatic overrides.

Nested mappings merge recursively. Scalars and sequences replace the previous value. The final merged mapping is validated once as a complete `AppConfig`. Unknown environment variables beginning with `MRL_` fail; only the explicit mapping in `config/loader.py` is accepted. Environment values are parsed only for declared integer and boolean fields; Decimal values remain decimal text.

## YAML safety and schema policy

The loader uses PyYAML's SafeLoader and a duplicate-key-rejecting mapping constructor. Invalid YAML, empty documents, non-mapping roots, duplicate keys, unknown model fields and unsupported schema versions fail. No YAML tags are evaluated and no environment interpolation or expression evaluation is supported. Schema version 1 is the only supported version; no migration code exists because no earlier released schema is present.

## Immutability

Pydantic models are frozen and reject extra fields. Strategy parameter dictionaries are recursively frozen; nested lists become tuples. A modified experiment must be represented by a newly validated configuration object. Financial assumptions use Decimal and reject binary float inputs, NaN, infinity and negative costs.

## Paths

Relative paths resolve against `project_root`; absolute child paths remain absolute. Relative paths that resolve outside the project root are rejected. Resolution uses `Path.resolve()` with `strict=False` and never creates directories or requires targets to exist. Explicit filesystem creation belongs to a later infrastructure operation.

## Hashing

- `configuration_hash(config)`: SHA-256 of the full validated configuration.
- `research_configuration_hash(config)`: SHA-256 of schema version, market data, strategy, portfolio, execution, validation and reproducibility fields.

Canonicalization sorts mapping keys, serializes Decimal values as normalized decimal strings, serializes enums by stable values, and emits compact UTF-8 JSON. The research hash excludes environment label, application version, filesystem paths and logging settings. It retains all configured economic, strategy, data, validation and random-seed assumptions. Both functions return lowercase 64-character hexadecimal SHA-256 digests.

## Public API

```python
from momentum_research_lab.config import load_config, research_configuration_hash

config = load_config(
    "configs/base.yaml",
    "configs/profiles/research.yaml",
    overrides={"execution": {"commission_bps": "10"}},
)
digest = research_configuration_hash(config)
```

No configuration is loaded at package import time.

## Validation status

The remote branch files have been committed and fetched for spot verification. A direct Git clone could not be established in the execution environment because GitHub DNS resolution failed. Consequently, no claim is made that the full configuration test suite, Ruff, or mypy has passed. Run the documented commands from a clean checkout before merging the draft pull request.
