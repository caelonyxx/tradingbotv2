# Stage 2 Implementation Traceability

| Requirement | Implementation | Verification |
|---|---|---|
| src-layout and install metadata | pyproject.toml, src/momentum_research_lab/ | tests/architecture/test_package_layout.py |
| Single package version source | version.py | tests/unit/test_package_metadata.py |
| Import outside source checkout | pyproject.toml | tests/integration/package/test_import_outside_repository.py |
| Strict typed configuration, unknown fields forbidden | config/models.py | tests/unit/config/test_models.py |
| Immutable nested configuration | Frozen Pydantic models and recursively frozen strategy parameters | nested strategy parameter and frozen model tests |
| Safe YAML and duplicate-key rejection | config/loader.py | tests/unit/config/test_loader.py |
| Merge precedence and restricted environment overrides | config/loader.py | environment/programmatic precedence tests |
| Decimal cost assumptions and long-only baseline | config/models.py | negative/float cost and exposure tests |
| Schema version behavior | ApplicationConfig | future-version rejection test |
| Path resolution without creation | PathsConfig.resolved() | path resolution and traversal tests |
| Full and research SHA-256 hashes | config/hashing.py | stability and economic-sensitivity tests |
| Profile loading integration | config/loader.py | tests/integration/config/test_configuration_loading.py |
| Typed identifiers and stable enums | domain/identifiers.py, domain/enums.py | tests/unit/domain/test_domain_models.py |
| Exact financial primitives and timestamp conversion | domain/primitives.py | unit and Hypothesis property tests |
| Instrument metadata and daily bar invariants | domain/instruments.py, domain/market_data.py | domain model invariant tests |
| Signal and target portfolio contracts | domain/signals.py | domain model invariant tests |
| Portfolio, order, fill, experiment, and event records | domain/portfolio.py, domain/orders.py, domain/experiments.py, domain/events.py | domain model invariant tests |
| Canonical versioned serialization | domain/serialization.py | canonical serialization unit test |

This matrix maps requirements to tests; it does not itself claim those tests passed. Actual run results are recorded only after execution in a suitable environment.
