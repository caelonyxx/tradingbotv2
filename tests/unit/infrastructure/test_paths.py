from pathlib import Path

import pytest

from momentum_research_lab.infrastructure.errors import PathResolutionError
from momentum_research_lab.infrastructure.paths import PathManager


def test_path_manager_resolves_relative_paths_without_changing_cwd(
    tmp_path: Path,
) -> None:
    manager = PathManager(tmp_path)
    before = Path.cwd()
    assert manager.resolve("data/bars.parquet") == tmp_path / "data" / "bars.parquet"
    assert Path.cwd() == before


def test_path_manager_rejects_relative_traversal(tmp_path: Path) -> None:
    manager = PathManager(tmp_path / "project")
    with pytest.raises(PathResolutionError):
        manager.resolve("../outside.txt")


def test_directory_creation_is_explicit(tmp_path: Path) -> None:
    manager = PathManager(tmp_path)
    with pytest.raises(PathResolutionError):
        manager.ensure_directory("new")
    created = manager.ensure_directory("new", create=True)
    assert created.is_dir()


def test_require_file_and_directory_validate_types(tmp_path: Path) -> None:
    manager = PathManager(tmp_path)
    file_path = tmp_path / "input.txt"
    file_path.write_text("data", encoding="utf-8")
    assert manager.require_file(file_path) == file_path
    assert manager.require_readable_file(file_path) == file_path
    assert manager.require_directory(tmp_path) == tmp_path
    with pytest.raises(PathResolutionError):
        manager.require_file("missing.txt")
    with pytest.raises(PathResolutionError):
        manager.require_directory(file_path)
