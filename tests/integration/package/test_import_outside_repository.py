"""Verify the package can be imported outside the source checkout."""

from __future__ import annotations

import subprocess
import sys


def test_installed_package_imports_outside_repository(tmp_path) -> None:
    """An editable or regular installation must not depend on the current directory."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import momentum_research_lab; "
            "assert momentum_research_lab.__version__ == '0.1.0'",
        ],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
