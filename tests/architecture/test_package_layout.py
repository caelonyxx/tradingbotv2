"""Architecture checks for the installed package layout."""

from __future__ import annotations

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = PROJECT_ROOT / "src" / "momentum_research_lab"


def test_package_uses_src_layout() -> None:
    """The import package must live below src/, not at repository root."""
    assert SOURCE_ROOT.is_dir()
    assert (SOURCE_ROOT / "__init__.py").is_file()


def test_package_version_has_single_source_of_truth() -> None:
    """The package initializer must expose the version module's value."""
    initializer = (SOURCE_ROOT / "__init__.py").read_text(encoding="utf-8")
    assert "from momentum_research_lab.version import __version__" in initializer
    assert "__version__ =" not in initializer


def test_current_package_modules_have_no_forbidden_imports() -> None:
    """Core package modules must not import presentation or application layers."""
    forbidden_roots = {"dashboard", "plotly", "streamlit", "fastapi"}
    for module_path in SOURCE_ROOT.rglob("*.py"):
        tree = ast.parse(module_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots = {alias.name.split(".", maxsplit=1)[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots = {node.module.split(".", maxsplit=1)[0]}
            else:
                continue
            assert roots.isdisjoint(forbidden_roots), (
                f"Forbidden import in {module_path.relative_to(PROJECT_ROOT)}: {roots}"
            )


def test_core_layer_import_boundaries_are_enforced() -> None:
    """Configuration and domain remain independent of infrastructure."""
    boundaries = {
        "config": {"momentum_research_lab.domain", "momentum_research_lab.infrastructure"},
        "domain": {"momentum_research_lab.config", "momentum_research_lab.infrastructure"},
        "infrastructure": {"momentum_research_lab.config"},
    }
    for package, forbidden in boundaries.items():
        package_root = SOURCE_ROOT / package
        for module_path in package_root.rglob("*.py"):
            tree = ast.parse(module_path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported = {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported = {node.module}
                else:
                    continue
                assert not any(
                    name == blocked or name.startswith(blocked + ".")
                    for name in imported
                    for blocked in forbidden
                ), (
                    f"Forbidden core dependency in {module_path.relative_to(PROJECT_ROOT)}: "
                    f"{imported}"
                )
