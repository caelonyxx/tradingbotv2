"""Offline collection of software and execution-environment metadata."""

from __future__ import annotations

import platform
import subprocess
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

_DEFAULT_PACKAGES = (
    "numpy",
    "scipy",
    "pyarrow",
    "pydantic",
    "PyYAML",
    "pytest",
    "ruff",
)


@dataclass(frozen=True, slots=True)
class SoftwareMetadata:
    """Immutable software environment description suitable for run manifests."""

    application_version: str
    python_version: str
    python_implementation: str
    operating_system: str
    platform_release: str
    architecture: str
    package_versions: tuple[tuple[str, str | None], ...]
    source_revision: str | None

    def as_dict(self) -> dict[str, object]:
        """Return a deterministic JSON-compatible mapping."""
        return {
            "application_version": self.application_version,
            "python_version": self.python_version,
            "python_implementation": self.python_implementation,
            "operating_system": self.operating_system,
            "platform_release": self.platform_release,
            "architecture": self.architecture,
            "package_versions": {
                name: package_version for name, package_version in self.package_versions
            },
            "source_revision": self.source_revision,
        }


def _package_version(name: str) -> str | None:
    try:
        return version(name)
    except PackageNotFoundError:
        return None


def _git_revision(repo_root: str | Path | None) -> str | None:
    if repo_root is None:
        return None
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"],
            cwd=Path(repo_root),
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    revision = result.stdout.strip()
    return revision or None


def collect_software_metadata(
    *,
    application_version: str | None = None,
    package_names: tuple[str, ...] = _DEFAULT_PACKAGES,
    repo_root: str | Path | None = None,
) -> SoftwareMetadata:
    """Collect local metadata without network access or import-time side effects."""
    app_version = application_version or _package_version("momentum-research-lab") or "unknown"
    packages = tuple(sorted((name, _package_version(name)) for name in set(package_names)))
    return SoftwareMetadata(
        application_version=app_version,
        python_version=platform.python_version(),
        python_implementation=platform.python_implementation(),
        operating_system=platform.system(),
        platform_release=platform.release(),
        architecture=platform.machine(),
        package_versions=packages,
        source_revision=_git_revision(repo_root),
    )
