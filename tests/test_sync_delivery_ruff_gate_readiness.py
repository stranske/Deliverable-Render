"""Tests for sync branch Gate readiness checks (issues #200/#203)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from unittest.mock import patch

import pytest
import scripts.sync_delivery_ruff_gate_readiness as readiness

SAMPLE_PYPROJECT = b"""
[tool.ruff.lint.per-file-ignores]
"scripts/**" = ["N806", "N816"]
"tools/**" = ["N806", "N816"]
"""


def _no_followup_comment_fields() -> dict[str, object]:
    return {
        "followup_issue_number": None,
        "followup_issue_unattributed_summary_for_head": False,
    }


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
    assert readiness._is_summary_check_name("python ci / logs summary") is False
    assert readiness._is_lint_ruff_check_name("python ci / lint-ruff") is True


def test_check_passes_requires_success() -> None:
    conclusions = {
        "summary": "failure",
        "python ci / lint-ruff": "success",
    }
    assert readiness._check_passes(conclusions, readiness._is_summary_check_name) is False
    assert readiness._check_passes(conclusions, readiness._is_lint_ruff_check_name) is True


def test_sync_core_unattributed_detects_matching_comment() -> None:
    head = "abcdef1234567890deadbeefcafebabe"
    comments = [
        {
            "body": (
                f"<!-- gate-summary: pr=196 head={head[:12]} -->\n"
                "unattributed summary finding on gate"
            ),
            "updated_at": "2026-01-02T00:00:00Z",
        },
    ]

    def fake_iter(repo: str, issue_number: int, *, token: str | None = None):
        assert issue_number == 196
        yield from comments

    with patch.object(readiness, "iter_issue_comments", side_effect=fake_iter):
        found = readiness.sync_core_unattributed_summary_for_head("o/r", 196, head)
    assert found is True


@pytest.mark.parametrize(
    "prior_gate_message, handoff_message, has_finding",
    [
        pytest.param("Unattributed summary finding.", None, False, id="gate-summary"),
        pytest.param(
            "Unattributed summary finding.",
            "The finding has cleared.",
            False,
            id="sync-core-cleared",
        ),
        pytest.param(
            "Unattributed summary finding.",
            "Retrying classification.",
            True,
            id="sync-core-no-finding-status",
        ),
        pytest.param(
            "All checks green.",
            "Reopened because the finding is still present.",
            True,
            id="sync-core-edited-reopen",
        ),
    ],
)
def test_sync_core_uses_latest_applicable_finding(
    prior_gate_message: str, handoff_message: str | None, has_finding: bool
) -> None:
    head = "abcdef1234567890deadbeefcafebabe"
    latest_body = (
        f"{handoff_message}\n<!-- sync-core/v1: handoff -->"
        if handoff_message is not None
        else f"<!-- gate-summary: pr=196 head={head[:12]} -->\nAll checks green."
    )
    prior_summary = {
        "body": f"<!-- gate-summary: pr=196 head={head[:12]} -->\n{prior_gate_message}",
        "created_at": "2026-01-01T00:00:00Z",
    }
    latest_comment = {
        "body": latest_body,
        "created_at": "2026-01-02T00:00:00Z",
    }
    comments = [prior_summary, latest_comment]
    if handoff_message is not None:
        # The API lists comments by creation time even when an older comment was edited later.
        latest_comment["created_at"] = "2025-12-31T00:00:00Z"
        latest_comment["updated_at"] = "2026-01-02T00:00:00Z"
        comments.reverse()

    with patch.object(readiness, "iter_issue_comments", return_value=iter(comments)):
        found = readiness.sync_core_unattributed_summary_for_head(
            "o/r", 196, head, comment_issue_number=197 if handoff_message is not None else None
        )
    assert found is has_finding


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
        pr_head_sha=blocked.sync_head_sha,
        pr_check_conclusions={},
        sync_core_unattributed_summary_for_head=False,
        **_no_followup_comment_fields(),
    )
    assert evidence.acceptance_met is False


def test_main_evidence_exit_one_when_ready_but_acceptance_incomplete() -> None:
    ready = _ready_readiness()
    with patch.object(
        readiness,
        "collect_evidence",
        return_value=readiness.EvidenceReport(
            readiness=ready,
            gate_runs=(),
            pr_head_sha=ready.sync_head_sha,
            pr_check_conclusions={
                "summary": "failure",
                "python ci / lint-ruff": "success",
            },
            sync_core_unattributed_summary_for_head=False,
            **_no_followup_comment_fields(),
        ),
    ):
        code = readiness._main(["--evidence", "--json"])
    assert code == 1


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
            pr_head_sha=blocked.sync_head_sha,
            pr_check_conclusions={},
            sync_core_unattributed_summary_for_head=False,
            **_no_followup_comment_fields(),
        ),
    ):
        code = readiness._main(["--evidence", "--json"])
    assert code == 2


def test_main_json_exit_code_not_ready(capsys: pytest.CaptureFixture[str]) -> None:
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
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is False
    assert payload["compare_status"] == "diverged"


def test_next_link_path_parses_github_pagination_header() -> None:
    link = (
        '<https://api.github.com/repos/o/r/issues/1/comments?per_page=100&page=2>; rel="next", '
        '<https://api.github.com/repos/o/r/issues/1/comments?per_page=100&page=5>; rel="last"'
    )
    assert readiness._next_link_path(link) == "/repos/o/r/issues/1/comments?per_page=100&page=2"
    assert readiness._next_link_path(None) is None


def test_token_from_env_prefers_gh_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert readiness.token_from_env() is None
    monkeypatch.setenv("GITHUB_TOKEN", "github-token")
    assert readiness.token_from_env() == "github-token"
    monkeypatch.setenv("GH_TOKEN", "gh-token")
    assert readiness.token_from_env() == "gh-token"


def test_issue_is_open_reflects_github_issue_state() -> None:
    with patch.object(readiness, "_request_json", return_value={"state": "open"}):
        assert readiness.issue_is_open("o/r", 197) is True
    with patch.object(readiness, "_request_json", return_value={"state": "closed"}):
        assert readiness.issue_is_open("o/r", 197) is False


def test_evidence_blocks_when_pr196_sync_core_reports_unattributed() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=4,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=True,
        followup_issue_number=None,
        followup_issue_unattributed_summary_for_head=False,
    )
    assert evidence.acceptance_met is False


def test_sync_core_ignores_gate_summary_with_wrong_pr_or_head() -> None:
    head = "abcdef1234567890deadbeefcafebabe"
    comments = [
        {
            "body": f"<!-- gate-summary: pr=999 head={head[:12]} -->\nunattributed summary",
            "updated_at": "2026-01-02T00:00:00Z",
        },
        {
            "body": "<!-- gate-summary: pr=196 head=000000000000 -->\nunattributed summary",
            "updated_at": "2026-01-03T00:00:00Z",
        },
    ]

    def fake_iter(repo: str, issue_number: int, *, token: str | None = None):
        yield from comments

    with patch.object(readiness, "iter_issue_comments", side_effect=fake_iter):
        found = readiness.sync_core_unattributed_summary_for_head("o/r", 196, head)
    assert found is False


def _ready_readiness() -> readiness.ReadinessReport:
    return readiness.ReadinessReport(
        repo="o/r",
        sync_branch="sync/workflows-delivery",
        sync_head_sha="a" * 40,
        main_fix_sha="91f40e5b9d39",
        fix_commit_reachable=True,
        pyproject_has_per_file_ignores=True,
        compare_status="ahead",
    )


def test_summary_check_pass_ignores_logs_summary_when_gate_summary_fails() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "failure",
            "python ci / logs summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        **_no_followup_comment_fields(),
    )
    assert evidence.summary_check_pass is False
    assert evidence.acceptance_met is False


def test_evidence_acceptance_met_when_gate_and_checks_green() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=9,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        followup_issue_number=197,
        followup_issue_unattributed_summary_for_head=False,
    )
    assert evidence.qualifying_gate_run is not None
    assert evidence.qualifying_gate_run.run_id == 9
    assert evidence.acceptance_met is True


def test_qualifying_gate_run_rejects_stale_head_sha() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=1,
                head_sha="b" * 40,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        **_no_followup_comment_fields(),
    )
    assert evidence.qualifying_gate_run is None
    assert evidence.acceptance_met is False


def test_qualifying_gate_run_rejects_sync_head_without_fix_ancestry() -> None:
    """Regression: historical green Gate on current head before re-seal must not qualify."""
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=46963114056,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=False,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        **_no_followup_comment_fields(),
    )
    assert evidence.qualifying_gate_run is None
    assert evidence.acceptance_met is False


def test_evidence_acceptance_not_met_when_summary_check_missing() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=1,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={"python ci / lint-ruff": "success"},
        sync_core_unattributed_summary_for_head=False,
        **_no_followup_comment_fields(),
    )
    assert evidence.acceptance_met is False


def test_evidence_blocks_when_followup_issue_reports_unattributed() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=2,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha=ready.sync_head_sha,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        followup_issue_number=197,
        followup_issue_unattributed_summary_for_head=True,
    )
    assert evidence.acceptance_met is False


def test_collect_gate_run_evidence_skips_incomplete_runs() -> None:
    runs_payload = [
        {"id": 1, "head_sha": "c" * 40, "conclusion": "success"},
        {"id": "bad", "head_sha": "d" * 40, "conclusion": "success"},
    ]

    def fake_request(path: str, *, token: str | None = None) -> object:
        if "/actions/workflows/" in path and "/runs" in path:
            return {"workflow_runs": runs_payload}
        if "/jobs" in path:
            return {"jobs": [{"name": "summary", "conclusion": "success"}]}
        raise AssertionError(f"unexpected path {path}")

    with (
        patch.object(readiness, "_request_json", side_effect=fake_request),
        patch.object(
            readiness,
            "fix_commit_reachable_from_head",
            return_value=(True, "ahead"),
        ),
    ):
        evidence_runs = readiness.collect_gate_run_evidence(
            "o/r",
            "sync/workflows-delivery",
            "91f40e5b9d39",
        )
    assert len(evidence_runs) == 1
    assert evidence_runs[0].run_id == 1
    assert evidence_runs[0].summary_job_conclusion == "success"


def test_summary_job_conclusion_reads_summary_job() -> None:
    payload = {
        "jobs": [
            {"name": "prepare", "conclusion": "success"},
            {"name": "summary", "conclusion": "success"},
            {"name": "other", "conclusion": "failure"},
        ]
    }
    with patch.object(readiness, "_request_json", return_value=payload):
        assert readiness.summary_job_conclusion("o/r", 42) == "success"


def test_pyproject_rejects_missing_n806_on_scripts() -> None:
    import base64

    bad = b"""
[tool.ruff.lint.per-file-ignores]
"scripts/**" = ["N816"]
"tools/**" = ["N806", "N816"]
"""
    payload = {"content": base64.b64encode(bad).decode("ascii")}

    with patch.object(readiness, "_request_json", return_value=payload):
        assert readiness.pyproject_has_sync_ruff_ignores("o/r", "ref") is False


def test_pr_check_conclusions_paginates_and_check_runs_win_over_status() -> None:
    head = "f" * 40
    page1_path = f"/repos/o/r/commits/{head}/check-runs?per_page=100"
    page2_path = f"/repos/o/r/commits/{head}/check-runs?per_page=100&page=2"

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        if path == page1_path:
            return (
                {
                    "check_runs": [
                        {"name": "python ci / lint-ruff", "conclusion": "success"},
                    ]
                },
                {"link": f'<{readiness.GITHUB_API + page2_path}>; rel="next"'},
            )
        if path == page2_path:
            return (
                {"check_runs": [{"name": "summary", "conclusion": "success"}]},
                {},
            )
        if path.endswith(f"/commits/{head}/status"):
            return {"statuses": [{"context": "summary", "state": "failure"}]}, {}
        raise AssertionError(path)

    with (
        patch.object(readiness, "pr_head_sha", return_value=head),
        patch.object(readiness, "_request_json_with_headers", side_effect=fake_request),
    ):
        conclusions = readiness.pr_check_conclusions("o/r", 196)
    assert conclusions["summary"] == "success"
    assert conclusions["python ci / lint-ruff"] == "success"


def test_sync_core_unattributed_finds_gate_summary_on_later_comment_page() -> None:
    head = "abcdef1234567890deadbeefcafebabe"
    first_page = [{"body": "noise", "updated_at": "2026-01-01T00:00:00Z"}]
    second_page = [
        {
            "body": (
                f"<!-- gate-summary: pr=196 head={head[:12]} -->\n"
                "unattributed summary finding on gate"
            ),
            "updated_at": "2026-01-02T00:00:00Z",
        }
    ]
    page1 = "/repos/o/r/issues/196/comments?per_page=100"
    page2 = "/repos/o/r/issues/196/comments?per_page=100&page=2"
    pages = {
        page1: (first_page, {"link": f'<{readiness.GITHUB_API + page2}>; rel="next"'}),
        page2: (second_page, {}),
    }

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        if path in pages:
            body, headers = pages[path]
            return body, headers
        raise AssertionError(path)

    with patch.object(readiness, "_request_json_with_headers", side_effect=fake_request):
        found = readiness.sync_core_unattributed_summary_for_head("o/r", 196, head)
    assert found is True


def test_pr_check_conclusions_merges_commit_status_context() -> None:
    head = "f" * 40

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        if path.endswith(f"/commits/{head}/check-runs?per_page=100"):
            return {"check_runs": []}, {}
        if path.endswith(f"/commits/{head}/status"):
            return {"statuses": [{"context": "summary", "state": "success"}]}, {}
        raise AssertionError(path)

    with (
        patch.object(readiness, "pr_head_sha", return_value=head),
        patch.object(readiness, "_request_json_with_headers", side_effect=fake_request),
    ):
        conclusions = readiness.pr_check_conclusions("o/r", 196)
    assert conclusions["summary"] == "success"


@pytest.mark.parametrize("pr_tracks_sync_head", [True, False], ids=["matching", "stale-pr"])
def test_collect_evidence_wires_readiness_gate_runs_and_checks(pr_tracks_sync_head: bool) -> None:
    ready = _ready_readiness()
    prior_head = "c" * 40
    pr_head = ready.sync_head_sha if pr_tracks_sync_head else prior_head

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        if path.endswith("/commits/sync%2Fworkflows-delivery"):
            return {"sha": ready.sync_head_sha}, {}
        if "/compare/" in path:
            return {"status": "ahead"}, {}
        if "pyproject.toml" in path:
            import base64

            return {"content": base64.b64encode(SAMPLE_PYPROJECT).decode("ascii")}, {}
        if "/actions/workflows/" in path:
            return {
                "workflow_runs": [
                    {"id": 76, "head_sha": prior_head, "conclusion": "success"},
                    {
                        "id": 77,
                        "head_sha": ready.sync_head_sha,
                        "conclusion": "success",
                    },
                ]
            }, {}
        if "/actions/runs/76/jobs" in path or "/actions/runs/77/jobs" in path:
            return {"jobs": [{"name": "summary", "conclusion": "success"}]}, {}
        if "/pulls/196" in path:
            return {"head": {"sha": pr_head}}, {}
        if path.endswith("/issues/197"):
            return {"state": "closed"}, {}
        if path.endswith(f"/commits/{pr_head}/check-runs?per_page=100"):
            return {
                "check_runs": [
                    {"name": "summary", "conclusion": "success"},
                    {"name": "python ci / lint-ruff", "conclusion": "success"},
                ]
            }, {}
        if path.endswith(f"/commits/{pr_head}/status"):
            return {"statuses": []}, {}
        raise AssertionError(path)

    with (
        patch.object(readiness, "_request_json_with_headers", side_effect=fake_request),
        patch.object(readiness, "iter_issue_comments", return_value=iter([])),
    ):
        evidence = readiness.collect_evidence(repo="o/r", token="t")
    assert evidence.readiness.ready_for_gate_evidence is True
    assert evidence.qualifying_gate_run is not None
    assert evidence.qualifying_gate_run.run_id == 77
    assert evidence.acceptance_met is pr_tracks_sync_head
    assert evidence.summary_check_pass is pr_tracks_sync_head
    assert evidence.lint_ruff_check_pass is pr_tracks_sync_head


@pytest.mark.parametrize(
    "comment_body, blocks_acceptance",
    [
        pytest.param(
            "<!-- gate-summary: pr=196 head={short_head} -->\nUnattributed summary finding.",
            True,
            id="gate-summary",
        ),
        pytest.param(
            "<!-- sync-core/v1 handoff pr=196 head={head} -->\n"
            "Reopened because `summary` is still present.",
            True,
            id="sync-core-reopen",
        ),
        pytest.param(
            "Reopened because the finding is still present.\n"
            "<!-- sync-core/v1: handoff fp=abc123 -->",
            True,
            id="sync-core-issue-level-reopen",
        ),
        pytest.param(
            "<!-- sync-core/v1: handoff-->\nReopened because the finding is still present.",
            True,
            id="sync-core-marker-only-reopen",
        ),
        pytest.param(
            "<!-- sync-core/v1 handoff pr=196 head=deadcafe1234 -->\n"
            "Reopened because the finding is still present.",
            False,
            id="sync-core-stale-head",
        ),
        pytest.param(
            "<!-- sync-core/v1 handoff pr=999 head={head} -->\n"
            "Reopened because the finding is still present.",
            False,
            id="sync-core-other-pr",
        ),
        pytest.param(
            "<!-- sync-core/v1 handoff pr=196 head={head} -->\nThe finding has cleared.",
            False,
            id="sync-core-cleared",
        ),
        pytest.param(
            "Reopened because the finding is still present.",
            False,
            id="unmarked-comment",
        ),
        pytest.param(
            "<!-- sync-core/v1 handoff-classification/v1 -->\nThe finding is still present.",
            False,
            id="sync-core-classification-comment",
        ),
    ],
)
def test_collect_evidence_scans_followup_issue_when_open(
    comment_body: str, blocks_acceptance: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    ready = _ready_readiness()
    head = ready.sync_head_sha

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        if path.endswith("/commits/sync%2Fworkflows-delivery"):
            return {"sha": head}, {}
        if "/compare/" in path:
            return {"status": "ahead"}, {}
        if "pyproject.toml" in path:
            import base64

            return {"content": base64.b64encode(SAMPLE_PYPROJECT).decode("ascii")}, {}
        if "/actions/workflows/" in path:
            return {"workflow_runs": [{"id": 77, "head_sha": head, "conclusion": "success"}]}, {}
        if "/actions/runs/77/jobs" in path:
            return {"jobs": [{"name": "summary", "conclusion": "success"}]}, {}
        if path.endswith("/issues/197"):
            return {"state": "open"}, {}
        if path.endswith("/issues/196/comments?per_page=100"):
            return [], {}
        if path.endswith("/issues/197/comments?per_page=100"):
            return [
                {
                    "body": f"<!-- gate-summary: pr=196 head={head[:12]} -->\nAll checks green.",
                    "updated_at": "2026-01-01T00:00:00Z",
                },
                {
                    "body": "The finding has cleared.\n<!-- sync-core/v1: handoff fp=abc123 -->",
                    "updated_at": "2026-01-01T01:00:00Z",
                },
            ], {
                "link": '<https://api.github.com/repos/o/r/issues/197/comments?per_page=100&page=2>; rel="next"'
            }
        if path.endswith("/issues/197/comments?per_page=100&page=2"):
            stale_head = head[:12] + "c" * 28
            return [
                {
                    "body": comment_body.format(head=head, short_head=head[:12]),
                    "created_at": "2026-01-02T00:00:00Z",
                },
                {
                    "body": (
                        f"<!-- sync-core/v1 handoff pr=196 head={stale_head} -->\n"
                        "The finding has cleared."
                    ),
                    "updated_at": "2026-01-03T00:00:00Z",
                },
                {
                    "body": (
                        "Rechecking the finding after the latest Gate run.\n"
                        "<!-- sync-core/v1: handoff -->"
                    ),
                    "updated_at": "2026-01-04T00:00:00Z",
                },
            ], {}
        if "/pulls/196" in path:
            return {"head": {"sha": head}}, {}
        if "/check-runs" in path:
            return {
                "check_runs": [
                    {"name": "summary", "conclusion": "success"},
                    {"name": "python ci / lint-ruff", "conclusion": "success"},
                ]
            }, {}
        if path.endswith("/status"):
            return {"statuses": []}, {}
        raise AssertionError(path)

    with patch.object(readiness, "_request_json_with_headers", side_effect=fake_request):
        code = readiness._main(["--repo", "o/r", "--evidence", "--json"])
    evidence = json.loads(capsys.readouterr().out)
    assert evidence["ready_for_gate_evidence"] is True
    assert evidence["qualifying_gate_run_id"] == 77
    assert evidence["pr_head_matches_sync_head"] is True
    assert evidence["summary_check_pass"] is True
    assert evidence["lint_ruff_check_pass"] is True
    assert evidence["sync_core_unattributed_summary_for_head"] is False
    assert evidence["acceptance_met"] is (not blocks_acceptance)
    assert code == (1 if blocks_acceptance else 0)
    assert evidence["followup_issue_number"] == 197
    assert evidence["followup_issue_unattributed_summary_for_head"] is blocks_acceptance


REOPEN_HANDOFF_HEAD = "7b4343b458da6921eb4a0200628d218fe0f6e1a8"


@pytest.mark.parametrize(
    "repo, pr_number, head, acceptance_met",
    [
        pytest.param(
            "stranske/Deliverable-Render",
            196,
            REOPEN_HANDOFF_HEAD,
            False,
            id="matching-head",
        ),
        pytest.param("stranske/Deliverable-Render", 196, "a" * 40, True, id="stale-head"),
        pytest.param(
            "stranske/Deliverable-Render",
            198,
            REOPEN_HANDOFF_HEAD,
            True,
            id="other-pr",
        ),
        pytest.param("o/r", 196, REOPEN_HANDOFF_HEAD, True, id="other-repo"),
    ],
)
def test_collect_evidence_scopes_real_followup_reopen(
    repo: str, pr_number: int, head: str, acceptance_met: bool
) -> None:
    # https://github.com/stranske/Deliverable-Render/issues/197#issuecomment-7544824455
    comment = {
        "body": (
            "<!-- sync-core/v1 handoff fp=17cd5ac7f7d9ab56 -->\n"
            "Reopened: this issue was closed as completed, but the same finding is still present on "
            "stranske/Deliverable-Render#196 head `7b4343b458da` (round 20261209T081558Z). "
            "Failing check/thread: https://github.com/stranske/Deliverable-Render/actions/runs/48235540260/job/148073241650"
        ),
        "created_at": "2026-12-09T08:16:34Z",
    }

    def fake_comments(
        repo: str, issue_number: int, *, token: str | None = None
    ) -> Iterator[dict[str, str]]:
        return iter([comment] if issue_number == 197 else [])

    with (
        patch.object(
            readiness,
            "assess_readiness",
            return_value=replace(_ready_readiness(), repo=repo, sync_head_sha=head),
        ),
        patch.object(
            readiness,
            "collect_gate_run_evidence",
            return_value=(readiness.GateRunEvidence(77, head, "success", "success", True),),
        ),
        patch.object(readiness, "pr_head_sha", return_value=head),
        patch.object(
            readiness,
            "commit_check_conclusions",
            return_value={"summary": "success", "python ci / lint-ruff": "success"},
        ),
        patch.object(readiness, "issue_is_open", return_value=True),
        patch.object(readiness, "iter_issue_comments", side_effect=fake_comments),
    ):
        evidence = readiness.collect_evidence(repo=repo, sync_pr_number=pr_number)

    assert evidence.acceptance_met is acceptance_met
    assert evidence.followup_issue_unattributed_summary_for_head is (not acceptance_met)


def test_pyproject_missing_on_ref_returns_false() -> None:
    import urllib.error

    def fake_request(path: str, *, token: str | None = None) -> object:
        raise urllib.error.HTTPError(path, 404, "not found", hdrs=None, fp=None)

    with patch.object(readiness, "_request_json", side_effect=fake_request):
        assert readiness.pyproject_has_sync_ruff_ignores("o/r", "sync/workflows-delivery") is False


def test_main_evidence_exit_success_when_acceptance_met() -> None:
    ready = _ready_readiness()
    gate_runs = (
        readiness.GateRunEvidence(
            run_id=3,
            head_sha=ready.sync_head_sha,
            workflow_conclusion="success",
            summary_job_conclusion="success",
            fix_commit_on_head_ancestry=True,
        ),
    )
    with patch.object(
        readiness,
        "collect_evidence",
        return_value=readiness.EvidenceReport(
            readiness=ready,
            gate_runs=gate_runs,
            pr_head_sha=ready.sync_head_sha,
            pr_check_conclusions={
                "summary": "success",
                "python ci / lint-ruff": "success",
            },
            sync_core_unattributed_summary_for_head=False,
            **_no_followup_comment_fields(),
        ),
    ):
        code = readiness._main(["--evidence", "--json"])
    assert code == 0


@pytest.mark.parametrize(
    "pr_head, summary_state, ruff_conclusion, sync_ruff_conclusion, ruff_via_status",
    [
        pytest.param("a" * 40, "success", "success", "success", False, id="matching-head"),
        pytest.param(
            "a" * 40,
            "failure",
            "success",
            "success",
            False,
            id="matching-head-failed-summary-status",
        ),
        pytest.param(
            "a" * 40, "success", "failure", "failure", False, id="matching-head-failed-ruff-check"
        ),
        pytest.param("c" * 40, "success", "success", "failure", False, id="different-prefix"),
        pytest.param("a" * 12 + "c" * 28, "success", "success", "failure", False, id="same-prefix"),
        pytest.param("c" * 40, "success", "success", None, False, id="green-pr-no-sync-checks"),
        pytest.param(
            "c" * 40, "success", "success", "success", False, id="different-heads-both-green"
        ),
        pytest.param(
            "a" * 12 + "c" * 28,
            "success",
            "success",
            "success",
            True,
            id="same-prefix-both-green",
        ),
        pytest.param("a" * 40, "success", "success", None, True, id="matching-head-green-statuses"),
        pytest.param(
            "c" * 40, "success", "success", None, True, id="different-head-green-statuses"
        ),
    ],
)
def test_collect_evidence_rejects_pr_checks_from_mismatched_head_sha(
    pr_head: str,
    summary_state: str,
    ruff_conclusion: str,
    sync_ruff_conclusion: str | None,
    ruff_via_status: bool,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Green PR checks certify the sync head only when the full SHAs match."""
    import base64

    sync_head = "a" * 40
    heads_match = pr_head == sync_head
    summary_passes = heads_match and summary_state == "success"
    ruff_passes = heads_match and ruff_conclusion == "success"
    expected_acceptance = summary_passes and ruff_passes
    check_requests: list[str] = []
    pyproject_requests: list[str] = []
    pr_head_reads = 0
    pr_commit_path = f"/repos/o/r/commits/{pr_head}"
    sync_commit_path = f"/repos/o/r/commits/{sync_head}"
    check_runs_path = f"{pr_commit_path}/check-runs?per_page=100"
    status_path = f"{pr_commit_path}/status"

    def fake_request(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        nonlocal pr_head_reads
        if path.endswith("/commits/sync%2Fworkflows-delivery"):
            return {"sha": sync_head}, {}
        if "/compare/" in path:
            return {"status": "ahead"}, {}
        if "pyproject.toml" in path:
            pyproject_requests.append(path)
            return {"content": base64.b64encode(SAMPLE_PYPROJECT).decode("ascii")}, {}
        if "/actions/workflows/" in path:
            return {
                "workflow_runs": [
                    {
                        "id": 77,
                        "head_sha": sync_head,
                        "conclusion": "success",
                    }
                ]
            }, {}
        if "/actions/runs/77/jobs" in path:
            return {"jobs": [{"name": "summary", "conclusion": "success"}]}, {}
        if "/pulls/196" in path:
            pr_head_reads += 1
            return {"head": {"sha": pr_head}}, {}
        if path.endswith("/issues/197"):
            return {"state": "closed"}, {}
        if path in (check_runs_path, f"{sync_commit_path}/check-runs?per_page=100"):
            check_requests.append(path)
            conclusion = ruff_conclusion if path == check_runs_path else sync_ruff_conclusion
            if conclusion is None or (path == check_runs_path and ruff_via_status):
                return {"check_runs": []}, {}
            return {"check_runs": [{"name": "python ci / lint-ruff", "conclusion": conclusion}]}, {}
        if path in (status_path, f"{sync_commit_path}/status"):
            check_requests.append(path)
            if path != status_path and sync_ruff_conclusion is None:
                return {"statuses": []}, {}
            statuses = [{"context": "summary", "state": summary_state}]
            if path == status_path and ruff_via_status:
                statuses.append({"context": "python ci / lint-ruff", "state": ruff_conclusion})
            return {"statuses": statuses}, {}
        raise AssertionError(f"unexpected path: {path}")

    with (
        patch.object(readiness, "_request_json_with_headers", side_effect=fake_request),
        patch.object(readiness, "iter_issue_comments", return_value=iter([])),
    ):
        code = readiness._main(["--repo", "o/r", "--evidence", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready_for_gate_evidence"] is True
    assert payload["qualifying_gate_run_id"] == 77
    assert payload["gate_runs"][0]["head_sha"] == sync_head
    assert payload["acceptance_met"] is expected_acceptance
    assert code == (0 if expected_acceptance else 1)
    assert payload["pr_head_sha"] == pr_head
    assert payload["pr_head_matches_sync_head"] is heads_match
    assert payload["summary_check_pass"] is summary_passes
    assert payload["lint_ruff_check_pass"] is ruff_passes
    assert payload["pr_check_conclusions"] == (
        {"summary": summary_state, "python ci / lint-ruff": ruff_conclusion} if heads_match else {}
    )
    assert pr_head_reads == 1
    assert pyproject_requests == [f"/repos/o/r/contents/pyproject.toml?ref={sync_head}"]
    assert check_requests == ([check_runs_path, status_path] if heads_match else [])


def test_evidence_report_rejects_mismatched_pr_head_sha() -> None:
    ready = _ready_readiness()
    evidence = readiness.EvidenceReport(
        readiness=ready,
        gate_runs=(
            readiness.GateRunEvidence(
                run_id=9,
                head_sha=ready.sync_head_sha,
                workflow_conclusion="success",
                summary_job_conclusion="success",
                fix_commit_on_head_ancestry=True,
            ),
        ),
        pr_head_sha="c" * 40,
        pr_check_conclusions={
            "summary": "success",
            "python ci / lint-ruff": "success",
        },
        sync_core_unattributed_summary_for_head=False,
        followup_issue_number=None,
        followup_issue_unattributed_summary_for_head=False,
    )
    assert evidence.pr_head_matches_sync_head is False
    assert evidence.summary_check_pass is False
    assert evidence.lint_ruff_check_pass is False
    assert evidence.acceptance_met is False
    payload = readiness._evidence_to_json(evidence)
    assert payload["pr_head_sha"] == "c" * 40
    assert payload["pr_head_matches_sync_head"] is False


def test_pr_check_conclusions_returns_empty_when_expected_head_mismatches() -> None:
    def fail_if_called(path: str, *, token: str | None = None) -> tuple[object, dict[str, str]]:
        raise AssertionError(f"should not fetch checks for mismatched SHA: {path}")

    with (
        patch.object(readiness, "pr_head_sha", return_value="c" * 40),
        patch.object(readiness, "_request_json_with_headers", side_effect=fail_if_called),
    ):
        conclusions = readiness.pr_check_conclusions(
            "o/r",
            196,
            expected_head_sha="a" * 40,
        )
    assert conclusions == {}


def test_assess_readiness_pins_pyproject_lookup_to_resolved_head_sha() -> None:
    seen_refs: list[str] = []

    def fake_pyproject(repo: str, ref: str, *, token: str | None = None) -> bool:
        seen_refs.append(ref)
        return True

    with (
        patch.object(readiness, "ref_sha", return_value="a" * 40),
        patch.object(readiness, "fix_commit_reachable_from_head", return_value=(True, "ahead")),
        patch.object(readiness, "pyproject_has_sync_ruff_ignores", side_effect=fake_pyproject),
    ):
        report = readiness.assess_readiness(repo="o/r")
    assert report.ready_for_gate_evidence is True
    assert seen_refs == ["a" * 40]
