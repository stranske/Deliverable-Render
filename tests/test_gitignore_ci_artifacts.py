"""Regression guard ensuring generated CI artifacts stay ignored and untracked."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_GENERATED_ARTIFACTS = ("coverage.json", "pytest-junit.xml")


def test_generated_ci_artifacts_are_ignored_and_untracked() -> None:
    """coverage.json and pytest-junit.xml must be gitignored and never tracked."""

    if not (_REPO_ROOT / ".git").exists():
        pytest.skip("git metadata unavailable in archived working tree")

    tracked = subprocess.run(
        ["git", "ls-files", *_GENERATED_ARTIFACTS],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert tracked.stdout.splitlines() == [], f"tracked generated artifacts: {tracked.stdout}"

    ignored = subprocess.run(
        ["git", "check-ignore", "--no-index", *_GENERATED_ARTIFACTS],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert ignored.returncode == 0, ignored.stderr or ignored.stdout
    assert set(ignored.stdout.splitlines()) == set(_GENERATED_ARTIFACTS)
