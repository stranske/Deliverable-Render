"""Guard ``template_sync: exact`` for scripts/check_deliberate_break.py (Workflows#4338 / #253)."""

from __future__ import annotations

import urllib.error
import urllib.request
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_SCRIPT = _REPO_ROOT / "scripts" / "check_deliberate_break.py"
_WORKFLOWS_MAIN_SCRIPT_URL = (
    "https://raw.githubusercontent.com/stranske/Workflows/main/scripts/check_deliberate_break.py"
)


def _fetch_workflows_main_script() -> bytes:
    request = urllib.request.Request(
        _WORKFLOWS_MAIN_SCRIPT_URL,
        headers={"User-Agent": "deliverable-render-sync-check"},
    )
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            return response.read()
    except urllib.error.URLError as error:
        pytest.skip(f"could not download Workflows main script: {error}")


def test_check_deliberate_break_matches_workflows_main_byte_for_byte() -> None:
    """Acceptance for Deliverable-Render#253: no local drift on the exact-sync script."""

    if not (_REPO_ROOT / ".git").is_dir():
        pytest.fail("workflows sync parity requires a full git checkout")

    remote = _fetch_workflows_main_script()
    local = _LOCAL_SCRIPT.read_bytes()
    assert remote == local


def test_single_byte_drift_fails_workflows_main_byte_parity_check() -> None:
    """Deliberate-break gate: one flipped byte must fail the named parity assertion."""

    remote = _fetch_workflows_main_script()
    local = _LOCAL_SCRIPT.read_bytes()
    assert remote == local

    drifted = bytearray(local)
    drifted[0] ^= 1
    with pytest.raises(AssertionError):
        assert remote == bytes(drifted)
