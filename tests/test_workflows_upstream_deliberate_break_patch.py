"""Verify the Workflows handoff patch applies to current stranske/Workflows main."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PATCH = _REPO_ROOT / ".github/upstream-patches/workflows-pr6196-check-deliberate-break.patch"
_LOCAL_SCRIPT = _REPO_ROOT / "scripts" / "check_deliberate_break.py"
_WF_MAIN_COMMIT_API = "https://api.github.com/repos/stranske/Workflows/commits/main"
_USER_AGENT = "deliverable-render-patch-check"


def _workflows_main_sha() -> str:
    request = urllib.request.Request(_WF_MAIN_COMMIT_API, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=90) as response:
        payload = json.loads(response.read())
    sha = payload.get("sha")
    if not isinstance(sha, str) or not sha:
        raise RuntimeError("Workflows main commit response lacked sha")
    return sha


def _fetch_workflows_main(relative_path: str, *, revision: str) -> bytes:
    url = f"https://raw.githubusercontent.com/stranske/Workflows/{revision}/{relative_path}"
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    last_error: urllib.error.URLError | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                return response.read()
        except urllib.error.URLError as error:
            last_error = error
            if attempt == 3:
                raise
            time.sleep(0.5 * (attempt + 1))
    if last_error is not None:
        raise last_error
    raise RuntimeError("unreachable")


def test_workflows_pr6196_patch_applies_to_main_and_matches_local_script(tmp_path: Path) -> None:
    """Regression: stale patches must not ship; applied result must match our exact-sync script."""

    if not _PATCH.is_file():
        pytest.fail(f"missing upstream patch: {_PATCH}")

    paths = (
        "scripts/check_deliberate_break.py",
        "templates/consumer-repo/scripts/check_deliberate_break.py",
        "tests/scripts/test_check_deliberate_break.py",
    )
    revision = _workflows_main_sha()
    for relative in paths:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(_fetch_workflows_main(relative, revision=revision))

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

    template_patched = (
        tmp_path / "templates" / "consumer-repo" / "scripts" / "check_deliberate_break.py"
    ).read_bytes()
    assert template_patched == _LOCAL_SCRIPT.read_bytes()


@pytest.mark.slow
def test_workflows_pr6196_patch_passes_deliberate_break_pytest(tmp_path: Path) -> None:
    """Task #253 step 1: patched Workflows main passes the upstream script test suite."""

    clone_dir = tmp_path / "workflows"
    clone = subprocess.run(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "https://github.com/stranske/Workflows.git",
            str(clone_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert clone.returncode == 0, clone.stderr or clone.stdout

    apply = subprocess.run(
        ["git", "apply", str(_PATCH)],
        cwd=clone_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert apply.returncode == 0, apply.stderr or apply.stdout

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/scripts/test_check_deliberate_break.py",
            "tests/scripts/test_check_deliberate_break_fallback_target_selection.py",
            "-m",
            "not slow",
            "--no-cov",
            "-q",
        ],
        cwd=clone_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
