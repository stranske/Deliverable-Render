"""Verify the Workflows handoff patch applies to current stranske/Workflows main."""

from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_PATCH = _REPO_ROOT / ".github/upstream-patches/workflows-pr6196-check-deliberate-break.patch"
_LOCAL_SCRIPT = _REPO_ROOT / "scripts" / "check_deliberate_break.py"
_WF_MAIN_COMMIT_API = "https://api.github.com/repos/stranske/Workflows/commits/main"
_USER_AGENT = "deliverable-render-patch-check"
_RATE_LIMIT_STATUS_CODES = frozenset({403, 429})
_TRANSIENT_HTTP_MIN_STATUS = 500
_GIT_NETWORK_ERROR_MARKERS = (
    "unable to access",
    "could not resolve host",
    "failed to connect",
    "connection reset",
    "connection refused",
    "timed out",
    "returned error: 429",
    "returned error: 500",
    "returned error: 502",
    "returned error: 503",
    "returned error: 504",
)
_PERMANENT_CLONE_FAILURE_MARKERS = (
    "pinnedpubkey",
    "ssl certificate problem",
)


def _request_headers(url: str) -> dict[str, str]:
    headers = {"User-Agent": _USER_AGENT}
    if urllib.parse.urlparse(url).hostname == "api.github.com":
        headers["Accept"] = "application/vnd.github+json"
        token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def _urlopen_bytes(
    url: str,
    *,
    max_attempts: int = 4,
    backoff_seconds: float = 0.5,
) -> bytes:
    request = urllib.request.Request(url, headers=_request_headers(url))
    for attempt in range(max_attempts):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data: bytes = response.read()
                return data
        except urllib.error.HTTPError as error:
            if error.code in _RATE_LIMIT_STATUS_CODES:
                pytest.skip(f"Workflows upstream fetch rate-limited (HTTP {error.code}): {error}")
            if error.code >= _TRANSIENT_HTTP_MIN_STATUS:
                if attempt == max_attempts - 1:
                    pytest.skip(
                        f"Workflows upstream fetch unavailable (HTTP {error.code}): {error}"
                    )
                time.sleep(backoff_seconds * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as error:
            if attempt == max_attempts - 1:
                pytest.skip(f"Workflows upstream fetch unavailable: {error}")
            time.sleep(backoff_seconds * (attempt + 1))
    raise RuntimeError("unreachable")


def _workflows_main_sha() -> str:
    payload = json.loads(_urlopen_bytes(_WF_MAIN_COMMIT_API))
    sha = payload.get("sha")
    if not isinstance(sha, str) or not sha:
        raise RuntimeError("Workflows main commit response lacked sha")
    return sha


def _fetch_workflows_main(relative_path: str, *, revision: str) -> bytes:
    url = f"https://raw.githubusercontent.com/stranske/Workflows/{revision}/{relative_path}"
    return _urlopen_bytes(url)


def _patch_already_applied(worktree: Path, patch_path: Path, local_script: Path) -> bool:
    subprocess.run(
        ["git", "apply", "--reverse", "--check", str(patch_path)],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=False,
    )
    local_bytes = local_script.read_bytes()
    upstream_script = worktree / "scripts" / "check_deliberate_break.py"
    upstream_template = (
        worktree / "templates" / "consumer-repo" / "scripts" / "check_deliberate_break.py"
    )
    if not (upstream_script.is_file() and upstream_template.is_file()):
        return False
    byte_match = (
        upstream_script.read_bytes() == local_bytes
        and upstream_template.read_bytes() == local_bytes
    )
    return byte_match


@pytest.mark.slow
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
    if check.returncode != 0:
        if _patch_already_applied(tmp_path, _PATCH, _LOCAL_SCRIPT):
            pytest.skip("upstream patch already applied on stranske/Workflows main")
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


def _clone_workflows_main(clone_dir: Path) -> None:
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
    if clone.returncode != 0:
        detail = (clone.stderr or clone.stdout).strip()
        lowered = detail.lower()
        permanent = any(marker in lowered for marker in _PERMANENT_CLONE_FAILURE_MARKERS)
        if not permanent and any(marker in lowered for marker in _GIT_NETWORK_ERROR_MARKERS):
            pytest.skip(f"Workflows upstream clone unavailable: {detail}")
        assert clone.returncode == 0, detail


@pytest.mark.slow
def test_workflows_pr6196_patch_passes_deliberate_break_pytest(tmp_path: Path) -> None:
    """Task #253 step 1: patched Workflows main passes the upstream script test suite."""

    clone_dir = tmp_path / "workflows"
    _clone_workflows_main(clone_dir)

    apply = subprocess.run(
        ["git", "apply", str(_PATCH)],
        cwd=clone_dir,
        capture_output=True,
        text=True,
        check=False,
    )
    if apply.returncode != 0 and _patch_already_applied(clone_dir, _PATCH, _LOCAL_SCRIPT):
        pytest.skip("upstream patch already applied on stranske/Workflows main")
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


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._stream = io.BytesIO(body)

    def read(self) -> bytes:
        return self._stream.read()

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        self._stream.close()


def test_patch_applies_test_is_marked_slow() -> None:
    """Network tests against live Workflows main must carry the slow marker."""

    marks = getattr(
        test_workflows_pr6196_patch_applies_to_main_and_matches_local_script,
        "pytestmark",
        [],
    )
    assert "slow" in {mark.name for mark in marks}


def test_workflows_main_sha_uses_token_and_retries_transient_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub API lookup sends auth when available and retries transient network errors."""

    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "test-token-123")
    seen_requests: list[urllib.request.Request] = []
    sleeps: list[float] = []

    def fake_urlopen(request: urllib.request.Request, timeout: int = 90) -> Any:
        seen_requests.append(request)
        if len(seen_requests) == 1:
            raise urllib.error.URLError("transient network blip")
        return _FakeResponse(json.dumps({"sha": "abc123def"}).encode("utf-8"))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    assert _workflows_main_sha() == "abc123def"
    assert len(seen_requests) == 2
    assert sleeps == [0.5]
    assert seen_requests[0].get_header("Authorization") == "Bearer test-token-123"


@pytest.mark.parametrize("status_code", [403, 429])
def test_workflows_main_sha_skips_on_rate_limit_without_retrying(
    monkeypatch: pytest.MonkeyPatch, status_code: int
) -> None:
    """Rate-limited GitHub API responses skip immediately instead of failing CI."""

    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(_request: urllib.request.Request, timeout: int = 90) -> Any:
        nonlocal attempts
        attempts += 1
        raise urllib.error.HTTPError(
            _WF_MAIN_COMMIT_API,
            status_code,
            "API rate limit exceeded",
            Message(),
            None,
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    with pytest.raises(pytest.skip.Exception, match="rate-limited"):
        _workflows_main_sha()
    assert attempts == 1
    assert sleeps == []


def test_workflows_main_sha_skips_when_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Persistent network failures skip after retries rather than failing tests."""

    attempts = 0
    sleeps: list[float] = []

    def fake_urlopen(_request: urllib.request.Request, timeout: int = 90) -> Any:
        nonlocal attempts
        attempts += 1
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    with pytest.raises(pytest.skip.Exception, match="unavailable"):
        _workflows_main_sha()
    assert attempts == 4
    assert sleeps == [0.5, 1.0, 1.5]


def test_fetch_workflows_main_skips_on_network_and_rate_limit_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raw GitHub fetches skip cleanly on offline or rate-limit responses."""

    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=90: (_ for _ in ()).throw(urllib.error.URLError("offline")),
    )
    with pytest.raises(pytest.skip.Exception, match="unavailable"):
        _fetch_workflows_main("scripts/check_deliberate_break.py", revision="abc123")

    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=90: (_ for _ in ()).throw(
            urllib.error.HTTPError(
                "https://raw.githubusercontent.com/stranske/Workflows/abc123/scripts/check_deliberate_break.py",
                429,
                "Too Many Requests",
                Message(),
                None,
            )
        ),
    )
    with pytest.raises(pytest.skip.Exception, match="rate-limited"):
        _fetch_workflows_main("scripts/check_deliberate_break.py", revision="abc123")


def test_patch_applies_skips_when_upstream_already_merged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Once upstream merges the patch and matches local scripts, the patch check skips."""

    local_bytes = _LOCAL_SCRIPT.read_bytes()
    monkeypatch.setattr(
        sys.modules[__name__],
        "_workflows_main_sha",
        lambda: "mergedsha",
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_fetch_workflows_main",
        lambda relative_path, *, revision: (
            local_bytes if relative_path.endswith("check_deliberate_break.py") else b"# merged\n"
        ),
    )

    with pytest.raises(pytest.skip.Exception, match="already applied"):
        test_workflows_pr6196_patch_applies_to_main_and_matches_local_script(tmp_path)


def test_patch_applies_fails_when_upstream_hunk_context_drifts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Genuine upstream drift without merging still fails when the slow test runs."""

    monkeypatch.setattr(
        sys.modules[__name__],
        "_workflows_main_sha",
        lambda: "driftedsha",
    )
    monkeypatch.setattr(
        sys.modules[__name__],
        "_fetch_workflows_main",
        lambda _relative_path, *, revision: b"# drifted upstream content\n",
    )

    with pytest.raises(AssertionError, match="patch does not apply"):
        test_workflows_pr6196_patch_applies_to_main_and_matches_local_script(tmp_path)


def test_default_ci_marker_expression_deselects_live_network_tests() -> None:
    """Gate's default marker filter must deselect both live-network Workflows tests."""

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-m",
            "not quarantine and not slow",
            "--no-cov",
            str(Path(__file__).resolve()),
        ],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    output = proc.stdout + proc.stderr
    assert proc.returncode == 0, output
    assert "test_workflows_pr6196_patch_applies_to_main_and_matches_local_script" not in output
    assert "test_workflows_pr6196_patch_passes_deliberate_break_pytest" not in output
    assert "test_patch_applies_test_is_marked_slow" in output


def test_urlopen_bytes_retries_5xx_and_http_exception_before_skipping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient HTTP 5xx and HTTPException responses retry and skip cleanly when exhausted."""

    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    attempts = 0

    def fail_503_once(_request: urllib.request.Request, timeout: int = 90) -> Any:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise urllib.error.HTTPError(
                _WF_MAIN_COMMIT_API, 503, "Service Unavailable", Message(), None
            )
        return _FakeResponse(b"ok")

    monkeypatch.setattr(urllib.request, "urlopen", fail_503_once)
    assert _urlopen_bytes(_WF_MAIN_COMMIT_API, max_attempts=3, backoff_seconds=0.25) == b"ok"
    assert attempts == 2
    assert sleeps == [0.25]

    sleeps.clear()
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=90: (_ for _ in ()).throw(
            urllib.error.HTTPError(_WF_MAIN_COMMIT_API, 502, "Bad Gateway", Message(), None)
        ),
    )
    with pytest.raises(pytest.skip.Exception, match="HTTP 502"):
        _urlopen_bytes(_WF_MAIN_COMMIT_API, max_attempts=2, backoff_seconds=0.25)
    assert sleeps == [0.25]

    sleeps.clear()
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda _req, timeout=90: (_ for _ in ()).throw(http.client.IncompleteRead(b"partial")),
    )
    with pytest.raises(pytest.skip.Exception, match="unavailable"):
        _urlopen_bytes(_WF_MAIN_COMMIT_API, max_attempts=2, backoff_seconds=0.25)
    assert sleeps == [0.25]


def test_urlopen_bytes_reraises_non_rate_limit_4xx(monkeypatch: pytest.MonkeyPatch) -> None:
    """Non-rate-limit 4xx errors (such as 404) fail fast instead of silently skipping."""

    attempts = 0

    def fail_404(_request: urllib.request.Request, timeout: int = 90) -> Any:
        nonlocal attempts
        attempts += 1
        raise urllib.error.HTTPError(_WF_MAIN_COMMIT_API, 404, "Not Found", Message(), None)

    monkeypatch.setattr(urllib.request, "urlopen", fail_404)
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _urlopen_bytes(_WF_MAIN_COMMIT_API)
    assert exc_info.value.code == 404
    assert attempts == 1


def _deliberate_break_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """Create a minimal tree with both upstream script paths."""

    worktree = tmp_path / "wt"
    script = worktree / "scripts" / "check_deliberate_break.py"
    template = worktree / "templates" / "consumer-repo" / "scripts" / "check_deliberate_break.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    template.parent.mkdir(parents=True, exist_ok=True)
    patch_path = tmp_path / "dummy.patch"
    patch_path.write_text("", encoding="utf-8")
    return worktree, patch_path


def test_patch_already_applied_requires_byte_parity_with_reverse_success(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Reverse apply succeeding alone is insufficient; upstream scripts must match local bytes."""

    worktree, patch_path = _deliberate_break_worktree(tmp_path)
    local_bytes = _LOCAL_SCRIPT.read_bytes()
    script = worktree / "scripts" / "check_deliberate_break.py"
    template = worktree / "templates" / "consumer-repo" / "scripts" / "check_deliberate_break.py"
    script.write_bytes(local_bytes)
    template.write_bytes(b"# differs from local\n")

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if args[:4] == ["git", "apply", "--reverse", "--check"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(f"unexpected subprocess: {args}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _patch_already_applied(worktree, patch_path, _LOCAL_SCRIPT) is False


def test_patch_already_applied_true_when_both_upstream_scripts_match_local(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both upstream scripts matching local bytes returns True when reverse check succeeds."""

    worktree, patch_path = _deliberate_break_worktree(tmp_path)
    local_bytes = _LOCAL_SCRIPT.read_bytes()
    script = worktree / "scripts" / "check_deliberate_break.py"
    template = worktree / "templates" / "consumer-repo" / "scripts" / "check_deliberate_break.py"
    script.write_bytes(local_bytes)
    template.write_bytes(local_bytes)

    def fake_run(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        if args[:4] == ["git", "apply", "--reverse", "--check"]:
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(f"unexpected subprocess: {args}")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert _patch_already_applied(worktree, patch_path, _LOCAL_SCRIPT) is True


def test_patch_already_applied_false_when_upstream_script_path_missing(tmp_path: Path) -> None:
    """Missing either upstream script path returns False even when the other matches."""

    worktree, patch_path = _deliberate_break_worktree(tmp_path)
    local_bytes = _LOCAL_SCRIPT.read_bytes()
    script = worktree / "scripts" / "check_deliberate_break.py"
    script.write_bytes(local_bytes)

    assert _patch_already_applied(worktree, patch_path, _LOCAL_SCRIPT) is False


def test_clone_workflows_main_skips_on_network_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """git clone network failures skip cleanly, while non-network errors still fail."""

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr="fatal: unable to access 'https://github.com/stranske/Workflows.git/': "
            "Could not resolve host: github.com",
        ),
    )
    with pytest.raises(pytest.skip.Exception, match="clone unavailable"):
        _clone_workflows_main(tmp_path / "workflows")

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr="fatal: destination path already exists and is not an empty directory.",
        ),
    )
    with pytest.raises(AssertionError, match="destination path already exists"):
        _clone_workflows_main(tmp_path / "workflows")

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr=(
                "fatal: unable to access 'https://github.com/stranske/Workflows.git/': "
                "SSL certificate problem: self-signed certificate"
            ),
        ),
    )
    with pytest.raises(AssertionError, match="SSL certificate problem"):
        _clone_workflows_main(tmp_path / "workflows")

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            args=["git", "clone"],
            returncode=128,
            stdout="",
            stderr=(
                "fatal: unable to access 'https://github.com/stranske/Workflows.git/': "
                "pinnedPubKey mismatch"
            ),
        ),
    )
    with pytest.raises(AssertionError, match="pinnedPubKey mismatch"):
        _clone_workflows_main(tmp_path / "workflows")
