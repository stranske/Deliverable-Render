"""Tests for sync branch Gate readiness checks (issue #200)."""

from __future__ import annotations

from unittest.mock import patch

import scripts.sync_delivery_ruff_gate_readiness as readiness

SAMPLE_PYPROJECT = b"""
[tool.ruff.lint.per-file-ignores]
"scripts/**" = ["N806", "N816"]
"tools/**" = ["N806", "N816"]
"""


def test_fix_commit_reachable_when_compare_ahead() -> None:
    with patch.object(readiness, "compare_status", return_value="ahead"):
        ok, status = readiness.fix_commit_reachable_from_head("o/r", "abc", "def")
    assert ok is True
    assert status == "ahead"


def test_fix_commit_not_reachable_when_diverged() -> None:
    with patch.object(readiness, "compare_status", return_value="diverged"):
        ok, status = readiness.fix_commit_reachable_from_head("o/r", "abc", "def")
    assert ok is False
    assert status == "diverged"


def test_pyproject_has_sync_ruff_ignores_parses_contents() -> None:
    import base64

    payload = {
        "content": base64.b64encode(SAMPLE_PYPROJECT).decode("ascii"),
    }

    def fake_request(path: str, *, token: str | None = None) -> object:
        assert "pyproject.toml" in path
        return payload

    with patch.object(readiness, "_request_json", side_effect=fake_request):
        assert readiness.pyproject_has_sync_ruff_ignores("o/r", "sync/workflows-delivery") is True


def test_assess_readiness_ready_when_both_checks_pass() -> None:
    with (
        patch.object(readiness, "ref_sha", return_value="headsha"),
        patch.object(
            readiness,
            "fix_commit_reachable_from_head",
            return_value=(True, "ahead"),
        ),
        patch.object(readiness, "pyproject_has_sync_ruff_ignores", return_value=True),
    ):
        report = readiness.assess_readiness(repo="o/r")
    assert report.ready_for_gate_evidence is True


def test_main_json_exit_code_not_ready() -> None:
    with patch.object(
        readiness,
        "assess_readiness",
        return_value=readiness.ReadinessReport(
            repo="o/r",
            sync_branch="sync/workflows-delivery",
            sync_head_sha="a" * 40,
            main_fix_sha="91f40e5b9d39",
            fix_commit_reachable=False,
            pyproject_has_per_file_ignores=False,
            compare_status="diverged",
        ),
    ):
        code = readiness._main(["--json"])
    assert code == 1
    # stdout captured implicitly — smoke via assess_readiness mock only
