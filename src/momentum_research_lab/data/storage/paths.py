"""Configured storage layout rooted in the Stage 2 data_root."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from momentum_research_lab.config.models import PathsConfig
from momentum_research_lab.infrastructure.paths import PathManager


@dataclass(frozen=True, slots=True)
class StorageLayout:
    data_root: Path

    def __post_init__(self) -> None:
        root = Path(self.data_root).expanduser().resolve()
        object.__setattr__(self, "data_root", root)

    @classmethod
    def from_paths_config(cls, paths: PathsConfig) -> StorageLayout:
        return cls(paths.resolved()["data_root"])

    def resolve(self, relative_path: str | Path) -> Path:
        return PathManager(self.data_root).resolve(relative_path)

    def ensure(self) -> StorageLayout:
        manager = PathManager(self.data_root)
        for name in ("raw", "normalized", "quarantine", "manifests", "catalog", "reports"):
            manager.ensure_directory(name, create=True)
        return self
