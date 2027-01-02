"""Guard ``template_sync: exact`` for scripts/check_deliberate_break.py (Workflows#4338 / #253)."""

from __future__ import annotations

import http.client
import os
import urllib.error
import urllib.request
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_LOCAL_SCRIPT = _REPO_ROOT / "scripts" / "check_deliberate_break.py"
_UPSTREAM_PATCH_DIR = _REPO_ROOT / ".github" / "upstream-patches"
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
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        message = f"could not download Workflows main script: {error}"
        if _running_in_ci():
            # Gate must not go green without actually comparing bytes.
            pytest.fail(message)
        pytest.skip(message)


def _running_in_ci() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true" or bool(os.environ.get("CI"))


@pytest.mark.xfail(
    strict=False,
    reason=(
        "Workflows main must merge the full deliberate-break upstream "
        "(stranske/Workflows#6196 is partial) before consumer exact sync."
    ),
)
def test_check_deliberate_break_matches_workflows_main_byte_for_byte() -> None:
    """Acceptance for Deliverable-Render#253: no local drift on the exact-sync script."""

    remote = _fetch_workflows_main_script()
    local = _LOCAL_SCRIPT.read_bytes()
    assert remote == local


@pytest.mark.xfail(
    strict=False,
    reason=(
        "Workflows main must merge the full deliberate-break upstream "
        "(stranske/Workflows#6196 is partial) before consumer exact sync."
    ),
)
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


class _BrokenResponse:
    """Response stub whose read() raises a transport error."""

    def __init__(self, error: Exception) -> None:
        self._error = error

    def __enter__(self) -> _BrokenResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        raise self._error


def _urlopen_returning(error: Exception) -> object:
    def _fake_urlopen(*_args: object, **_kwargs: object) -> _BrokenResponse:
        return _BrokenResponse(error)

    return _fake_urlopen


def test_incomplete_read_fails_in_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """A truncated response body must fail the parity check in Gate."""

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _urlopen_returning(http.client.IncompleteRead(b"partial")),
    )
    with pytest.raises(pytest.fail.Exception, match="could not download"):
        _fetch_workflows_main_script()


def test_read_timeout_skips_outside_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """A read timeout still skips rather than fails outside CI."""

    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        _urlopen_returning(TimeoutError("read timed out")),
    )
    with pytest.raises(pytest.skip.Exception, match="could not download"):
        _fetch_workflows_main_script()


def test_no_workflows_fix_is_staged_as_a_local_patch() -> None:
    """A Workflows fix must land in Workflows; a patch stored here delivers nothing (#324)."""

    staged = sorted(
        path.relative_to(_REPO_ROOT).as_posix()
        for path in _UPSTREAM_PATCH_DIR.rglob("*")
        if path.suffix in {".patch", ".diff"}
    )
    assert staged == [], f"open a stranske/Workflows pull request instead of storing {staged}"
