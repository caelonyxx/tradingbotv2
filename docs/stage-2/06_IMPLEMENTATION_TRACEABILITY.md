# Stage 2 Implementation Traceability

| Requirement | Implementation | Verification |
|---|---|---|
| `src/` layout and install metadata | `pyproject.toml`, `src/momentum_research_lab/` | `tests/architecture/test_package_layout.py` |
| Single package version source | `version.py` | `tests/unit/test_package_metadata.py` |
| Import outside source checkout | `pyproject.toml` | `tests/integration/package/test_import_outside_repository.py` |
| Strict typed configuration, unknown fields forbidden | `config/models.py` | `tests/unit/config/test_models.py` |
| Immutable nested configuration | Frozen Pydantic models and recursively frozen strategy parameters | `test_nested_strategy_parameters_are_immutable`, `test_config_models_are_frozen` |
| Safe YAML and duplicate-key rejection | `config/loader.py` | `tests/unit/config/test_loader.py` |
| Merge precedence and restricted environment overrides | `config/loader.py` | environment/programmatic precedence tests |
| Decimal cost assumptions and long-only baseline | `config/models.py` | negative/float cost and exposure tests |
| Schema version behavior | `ApplicationConfig` | future-version rejection test |
| Path resolution without creation | `PathsConfig.resolved()` | path resolution and traversal tests |
| Full and research SHA-256 hashes | `config/hashing.py` | stability and economic-sensitivity tests |
| Profile loading integration | `config/loader.py` | `tests/integration/config/test_configuration_loading.py` |

This matrix maps requirements to tests; it does not itself claim those tests passed. Actual run results are recorded only after execution in a suitable environment.
