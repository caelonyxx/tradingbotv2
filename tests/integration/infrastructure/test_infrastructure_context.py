"""Cross-module run-context, configuration and infrastructure integration."""

import io
import json
import subprocess
import sys
from pathlib import Path

from momentum_research_lab.config import load_config, research_configuration_hash
from momentum_research_lab.domain.enums import Environment
from momentum_research_lab.infrastructure.hashing import sha256_metadata
from momentum_research_lab.infrastructure.logging import configure_logging, get_logger, log_context
from momentum_research_lab.infrastructure.metadata import collect_software_metadata
from momentum_research_lab.infrastructure.run_context import create_run_context
from momentum_research_lab.version import __version__


def test_configuration_hash_flows_into_run_context_and_logs() -> None:
    config = load_config(
        "configs/base.yaml",
        "configs/profiles/research.yaml",
        environment={},
    )
    config_hash = research_configuration_hash(config)
    context = create_run_context(
        configuration_hash=config_hash,
        software_version=__version__,
        environment=Environment(config.application.environment.value),
        random_seed=config.reproducibility.random_seed,
        code_revision="test-revision",
    )
    metadata = collect_software_metadata(
        application_version=__version__,
        package_names=("numpy", "pydantic"),
    )
    metadata_hash = sha256_metadata(metadata.as_dict())
    assert len(metadata_hash) == 64

    stream = io.StringIO()
    logger_name = "mrl.integration.context"
    logger = configure_logging(
        config.logging.model_copy(update={"output": "stderr", "format": "json"}),
        logger_name=logger_name,
        stream=stream,
    )
    with log_context(run_id=str(context.run_id), configuration_hash=config_hash):
        get_logger(logger_name).info("run initialized")
    payload = json.loads(stream.getvalue())
    assert payload["context"]["run_id"] == str(context.run_id)
    assert payload["context"]["configuration_hash"] == config_hash
    assert context.software_version == __version__
    logger.handlers.clear()


def test_path_manager_and_atomic_write_work_together(tmp_path: Path) -> None:
    from momentum_research_lab.infrastructure.filesystem import atomic_write_text
    from momentum_research_lab.infrastructure.paths import PathManager

    paths = PathManager(tmp_path)
    output_dir = paths.ensure_directory("runs", create=True)
    output = paths.resolve("runs/manifest.json")
    atomic_write_text(output, '{"status":"ok"}')
    assert paths.require_readable_file(output).read_text(encoding="utf-8") == '{"status":"ok"}'
    assert output.parent == output_dir


def test_infrastructure_imports_have_no_filesystem_or_logging_side_effects(
    tmp_path: Path,
) -> None:
    code = """
import logging
from pathlib import Path

handlers_before = tuple(logging.getLogger().handlers)
import momentum_research_lab.infrastructure.errors
import momentum_research_lab.infrastructure.filesystem
import momentum_research_lab.infrastructure.hashing
import momentum_research_lab.infrastructure.logging
import momentum_research_lab.infrastructure.metadata
import momentum_research_lab.infrastructure.paths
import momentum_research_lab.infrastructure.run_context
import momentum_research_lab.infrastructure.serialization
assert tuple(logging.getLogger().handlers) == handlers_before
assert not tuple(Path('.').iterdir())
"""
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
