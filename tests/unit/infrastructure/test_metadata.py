from pathlib import Path

from momentum_research_lab.infrastructure.metadata import collect_software_metadata


def test_software_metadata_is_local_and_deterministic() -> None:
    metadata = collect_software_metadata(
        application_version="0.1.0",
        package_names=("pytest", "package-that-does-not-exist"),
    )
    assert metadata.application_version == "0.1.0"
    assert metadata.python_version
    assert metadata.python_implementation
    assert metadata.operating_system
    versions = dict(metadata.package_versions)
    assert versions["pytest"]
    assert versions["package-that-does-not-exist"] is None
    assert metadata.source_revision is None
    assert metadata.as_dict()["package_versions"]["pytest"] == versions["pytest"]


def test_metadata_does_not_require_git_metadata(tmp_path: Path) -> None:
    metadata = collect_software_metadata(repo_root=tmp_path, package_names=())
    assert metadata.source_revision is None
