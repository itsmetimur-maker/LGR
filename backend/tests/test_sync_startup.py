from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[1] / "run.py"


def test_api_is_only_available_cloud_startup_mode():
    result = subprocess.run([sys.executable, str(RUNNER), "--help"],
                            capture_output=True, text=True, encoding="utf-8",
                            env={**os.environ, "PYTHONIOENCODING":"utf-8"})
    assert result.returncode == 0
    assert "--provider-sync" in result.stdout
    assert "--cloud-sync" not in result.stdout


@pytest.mark.parametrize("flag", ["--cloud-sync", "--cloud-setup", "--remember-cloud-password"])
def test_removed_startup_flags_are_rejected(flag):
    result = subprocess.run([sys.executable, str(RUNNER), flag], capture_output=True)
    assert result.returncode == 2
