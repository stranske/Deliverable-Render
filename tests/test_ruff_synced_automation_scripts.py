"""Ruff must not block Workflows-synced automation scripts on pep8-naming."""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _per_file_ignores() -> dict[str, list[str]]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    lint = data.get("tool", {}).get("ruff", {}).get("lint", {})
    raw = lint.get("per-file-ignores", {})
    return {key: list(value) for key, value in raw.items()}


def test_synced_automation_paths_ignore_compressed_exception_tuple_names() -> None:
    ignores = _per_file_ignores()
    for pattern in ("scripts/**", "tools/**"):
        assert pattern in ignores, f"missing per-file-ignores entry for {pattern}"
        assert "N816" in ignores[pattern]
        assert "N806" in ignores[pattern]


def test_ruff_clean_on_scripts_and_tools() -> None:
    result = subprocess.run(
        ["ruff", "check", "scripts", "tools"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
