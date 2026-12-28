"""Explicit, traversal-safe path resolution and filesystem preconditions."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from momentum_research_lab.infrastructure.errors import PathResolutionError


@dataclass(frozen=True, slots=True)
class PathManager:
    """Resolve project paths without changing cwd or creating files implicitly."""

    project_root: Path

    def __post_init__(self) -> None:
        root = Path(self.project_root).expanduser().resolve()
        object.__setattr__(self, "project_root", root)

    def resolve(self, path: str | Path, *, allow_outside_root: bool = False) -> Path:
        """Resolve a path; relative paths must remain under project_root."""
        candidate = Path(path).expanduser()
        if candidate.is_absolute():
            resolved = candidate.resolve()
        else:
            resolved = (self.project_root / candidate).resolve()
        if not allow_outside_root and not resolved.is_relative_to(self.project_root):
            raise PathResolutionError(
                "resolved path escapes project_root",
                context={"path": str(path), "project_root": str(self.project_root)},
            )
        return resolved

    def require_file(self, path: str | Path) -> Path:
        """Resolve and require an existing regular file."""
        resolved = self.resolve(path)
        if not resolved.is_file():
            raise PathResolutionError(
                "required file does not exist or is not a regular file",
                context={"path": str(resolved)},
            )
        return resolved

    def require_directory(self, path: str | Path) -> Path:
        """Resolve and require an existing directory."""
        resolved = self.resolve(path)
        if not resolved.is_dir():
            raise PathResolutionError(
                "required directory does not exist",
                context={"path": str(resolved)},
            )
        return resolved

    def ensure_directory(self, path: str | Path, *, create: bool = False) -> Path:
        """Return an existing directory, creating it only when create=True."""
        resolved = self.resolve(path)
        if resolved.exists():
            if not resolved.is_dir():
                raise PathResolutionError(
                    "path exists but is not a directory",
                    context={"path": str(resolved)},
                )
            return resolved
        if not create:
            raise PathResolutionError(
                "directory does not exist; pass create=True for explicit creation",
                context={"path": str(resolved)},
            )
        try:
            resolved.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise PathResolutionError(
                "unable to create directory",
                context={"path": str(resolved), "error": str(exc)},
            ) from exc
        return resolved

    def require_readable_file(self, path: str | Path) -> Path:
        """Require a regular file that the process can open for reading."""
        resolved = self.require_file(path)
        try:
            with resolved.open("rb"):
                pass
        except OSError as exc:
            raise PathResolutionError(
                "file is not readable",
                context={"path": str(resolved), "error": str(exc)},
            ) from exc
        return resolved

    def require_writable_directory(self, path: str | Path) -> Path:
        """Require an existing directory with write and execute access."""
        resolved = self.require_directory(path)
        if not resolved.stat().st_mode:
            raise PathResolutionError("directory metadata is unavailable")
        import os

        if not os.access(resolved, os.W_OK | os.X_OK):
            raise PathResolutionError(
                "directory is not writable",
                context={"path": str(resolved)},
            )
        return resolved
