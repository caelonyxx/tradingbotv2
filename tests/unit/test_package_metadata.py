"""Tests for stable package metadata."""

from momentum_research_lab import __version__


def test_package_version_is_nonempty_semver_like_string() -> None:
    """The package exposes a non-empty, three-component version string."""
    components = __version__.split(".")
    assert len(components) == 3
    assert all(component.isdigit() for component in components)
