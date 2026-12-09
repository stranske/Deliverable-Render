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


def test_check_name_matchers() -> None:
    assert readiness._is_summary_check_name("summary") is True
    assert readiness._is_summary_check_name("python ci / summary") is True
    assert readiness._is_lint_ruff_check_name("python ci / lint-ruff") is True


def test_check_passes_requires_success() -> None:
    conclusions = {
        "summary": "failure",
        "python ci / lint-ruff": "success",
    }
    assert readiness._check_passes(conclusions, readiness._is_summary_check_name) is False
    assert readiness._check_passes(conclusions, readiness._is_lint_ruff_check_name) is True


def test_sync_core_unattributed_detects_matching_comment() -> None:
    comments = [
        {"body": "All green on abcdef1234567890"},
        {"body": "unattributed summary finding for abcdef123456 deadbeef"},
    ]

    def fake_request(path: str, *, token: str | None = None) -> object:
        assert "/comments" in path
        return comments

    with patch.object(readiness, "_request_json", side_effect=fake_request):
        found = readiness.sync_core_unattributed_summary_for_head(
            "o/r",
            196,
            "abcdef1234567890deadbeefcafe",
        )
    assert found is True


def test_evidence_acceptance_not_met_when_readiness_blocks() -> None:
    blocked = readiness.ReadinessReport(
        repo="o/r",
        sync_branch="sync/workflows-delivery",
        sync_head_sha="a" * 40,
        main_fix_sha="91f40e5b9d39",
        fix_commit_reachable=False,
        pyproject_has_per_file_ignores=False,
        compare_status="diverged",
    )
    evidence = readiness.EvidenceReport(
        readiness=blocked,
        gate_runs=(),
        pr_check_conclusions={},
        sync_core_unattributed_summary_for_head=False,
    )
    assert evidence.acceptance_met is False


def test_main_evidence_exit_blocked_when_not_ready() -> None:
    blocked = readiness.ReadinessReport(
        repo="o/r",
        sync_branch="sync/workflows-delivery",
        sync_head_sha="a" * 40,
        main_fix_sha="91f40e5b9d39",
        fix_commit_reachable=False,
        pyproject_has_per_file_ignores=False,
        compare_status="diverged",
    )
    with patch.object(
        readiness,
        "collect_evidence",
        return_value=readiness.EvidenceReport(
            readiness=blocked,
            gate_runs=(),
            pr_check_conclusions={},
            sync_core_unattributed_summary_for_head=False,
        ),
    ):
        code = readiness._main(["--evidence", "--json"])
    assert code == 2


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
