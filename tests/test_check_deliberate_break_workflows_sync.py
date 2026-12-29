"""Guard ``template_sync: exact`` for scripts/check_deliberate_break.py (Workflows#4338 / #253)."""

from __future__ import annotations

import os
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
            payload: bytes = response.read()
            return payload
    except urllib.error.URLError as error:
        message = f"could not download Workflows main script: {error}"
        if _running_in_ci():
            # Gate must not go green without actually comparing bytes.
            pytest.fail(message)
        pytest.skip(message)


def _running_in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true" or bool(os.environ.get("CI"))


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


def _raise_url_error(*_args: object, **_kwargs: object) -> None:
    raise urllib.error.URLError("network unreachable")


def test_download_failure_fails_in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """An unreachable Workflows raw URL must not silently skip the parity check in Gate."""

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(urllib.request, "urlopen", _raise_url_error)
    with pytest.raises(pytest.fail.Exception, match="could not download"):
        _fetch_workflows_main_script()


def test_download_failure_skips_outside_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """Offline local runs still skip rather than fail."""

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(urllib.request, "urlopen", _raise_url_error)
    with pytest.raises(pytest.skip.Exception, match="could not download"):
        _fetch_workflows_main_script()
