"""Core package imports must not mutate the working directory."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_core_imports_have_no_filesystem_side_effects(tmp_path: Path) -> None:
    script = """
from pathlib import Path
before = set(Path('.').iterdir())
import momentum_research_lab
import momentum_research_lab.config
import momentum_research_lab.domain
import momentum_research_lab.infrastructure
after = set(Path('.').iterdir())
assert after == before, (before, after)
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
