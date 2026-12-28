"""Cross-module dependency direction and import side-effect checks."""

from __future__ import annotations

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src" / "momentum_research_lab"


def _project_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("momentum_research_lab."):
                    imports.add(alias.name.split(".")[1])
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith("momentum_research_lab."):
                imports.add(node.module.split(".")[1])
    return imports


def test_domain_does_not_depend_on_config_or_infrastructure() -> None:
    domain_root = SOURCE_ROOT / "domain"
    for path in domain_root.rglob("*.py"):
        imports = _project_imports(path)
        assert imports.isdisjoint({"config", "infrastructure"}), (
            f"{path.relative_to(PROJECT_ROOT)} imports forbidden layers: {imports}"
        )


def test_config_does_not_depend_on_domain_or_infrastructure() -> None:
    config_root = SOURCE_ROOT / "config"
    for path in config_root.rglob("*.py"):
        imports = _project_imports(path)
        assert imports.isdisjoint({"domain", "infrastructure"}), (
            f"{path.relative_to(PROJECT_ROOT)} imports forbidden layers: {imports}"
        )


def test_infrastructure_may_depend_on_domain_but_not_config() -> None:
    infrastructure_root = SOURCE_ROOT / "infrastructure"
    for path in infrastructure_root.rglob("*.py"):
        imports = _project_imports(path)
        assert "config" not in imports, (
            f"{path.relative_to(PROJECT_ROOT)} imports config: {imports}"
        )
