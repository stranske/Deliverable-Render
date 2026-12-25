"""Verify the Workflows handoff patch applies to current stranske/Workflows main."""

from __future__ import annotations

import subprocess
import urllib.request
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PATCH = _REPO_ROOT / ".github/upstream-patches/workflows-pr6196-check-deliberate-break.patch"
_LOCAL_SCRIPT = _REPO_ROOT / "scripts" / "check_deliberate_break.py"
_WF_MAIN = "https://raw.githubusercontent.com/stranske/Workflows/main"


def _fetch_workflows_main(relative_path: str) -> bytes:
    url = f"{_WF_MAIN}/{relative_path}"
    request = urllib.request.Request(url, headers={"User-Agent": "deliverable-render-patch-check"})
    with urllib.request.urlopen(request, timeout=90) as response:
        return response.read()


def test_workflows_pr6196_patch_applies_to_main_and_matches_local_script(tmp_path: Path) -> None:
    """Regression: stale patches must not ship; applied result must match our exact-sync script."""

    if not _PATCH.is_file():
        pytest.fail(f"missing upstream patch: {_PATCH}")

    paths = (
        "scripts/check_deliberate_break.py",
        "templates/consumer-repo/scripts/check_deliberate_break.py",
        "tests/scripts/test_check_deliberate_break.py",
    )
    for relative in paths:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_fetch_workflows_main(relative))

    check = subprocess.run(
        ["git", "apply", "--check", str(_PATCH)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert check.returncode == 0, check.stderr or check.stdout

    apply = subprocess.run(
        ["git", "apply", str(_PATCH)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert apply.returncode == 0, apply.stderr or apply.stdout

    patched = (tmp_path / "scripts" / "check_deliberate_break.py").read_bytes()
    assert patched == _LOCAL_SCRIPT.read_bytes()
