"""Read-only checks for issues #200/#203: sync branch Gate evidence after PR #198."""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import tomllib
import urllib.error
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

GATE_SUMMARY_MARKER_RE = re.compile(
    r"<!--\s*gate-summary:\s*pr=(\d+)\s+head=([0-9a-f]{12})\s*-->",
    re.IGNORECASE,
)
SYNC_CORE_HANDOFF_MARKER_RE = re.compile(r"<!--\s*sync-core/v1:?\s+handoff(?=\s|-->)([^>]*)-->")
SYNC_CORE_HANDOFF_SCOPE_RE = re.compile(
    r"(?<![\w./-])(?P<repo>[\w.-]+/[\w.-]+)#(?P<pr>\d+)\s+head\s+`(?P<head>[0-9a-f]{12,40})`",
    re.IGNORECASE,
)
SYNC_CORE_FINDING_RE = re.compile(
    r"(?:\bfinding\b|`summary`)\s+(?:(?P<present>(?:is\s+)?still\s+present)"
    r"|has\s+cleared|is\s+no\s+longer\s+present)\b",
    re.IGNORECASE,
)

GITHUB_API = "https://api.github.com"
DEFAULT_REPO = "stranske/Deliverable-Render"
DEFAULT_SYNC_BRANCH = "sync/workflows-delivery"
DEFAULT_SYNC_PR_NUMBER = 196
# Open unattributed follow-up issue for sync PR #196 (checked when issue state is open).
DEFAULT_FOLLOWUP_ISSUE_NUMBER = 197
GATE_WORKFLOW_FILE = "pr-00-gate.yml"
# Merged PR #198 — Ruff per-file-ignores for Workflows-synced scripts/tools.
DEFAULT_MAIN_FIX_SHA = "91f40e5b9d39"


@dataclass(frozen=True, slots=True)
class ReadinessReport:
    repo: str
    sync_branch: str
    sync_head_sha: str
    main_fix_sha: str
    fix_commit_reachable: bool
    pyproject_has_per_file_ignores: bool
    compare_status: str

    @property
    def ready_for_gate_evidence(self) -> bool:
        return self.fix_commit_reachable and self.pyproject_has_per_file_ignores


@dataclass(frozen=True, slots=True)
class GateRunEvidence:
    run_id: int
    head_sha: str
    workflow_conclusion: str | None
    summary_job_conclusion: str | None
    fix_commit_on_head_ancestry: bool


@dataclass(frozen=True, slots=True)
class EvidenceReport:
    readiness: ReadinessReport
    gate_runs: tuple[GateRunEvidence, ...]
    pr_head_sha: str
    pr_check_conclusions: dict[str, str]
    sync_core_unattributed_summary_for_head: bool
    followup_issue_number: int | None
    followup_issue_unattributed_summary_for_head: bool

    @property
    def pr_head_matches_sync_head(self) -> bool:
        return bool(self.pr_head_sha) and self.pr_head_sha == self.readiness.sync_head_sha

    @property
    def qualifying_gate_run(self) -> GateRunEvidence | None:
        sync_head = self.readiness.sync_head_sha
        if not sync_head:
            return None
        for run in self.gate_runs:
            if (
                run.head_sha == sync_head
                and run.fix_commit_on_head_ancestry
                and run.workflow_conclusion == "success"
                and run.summary_job_conclusion == "success"
            ):
                return run
        return None

    @property
    def summary_check_pass(self) -> bool:
        if not self.pr_head_matches_sync_head:
            return False
        # ``gh pr checks`` exposes the Gate commit status as check name ``summary``.
        if "summary" in self.pr_check_conclusions:
            return self.pr_check_conclusions["summary"] == "success"
        return _check_passes(self.pr_check_conclusions, _is_summary_check_name)

    @property
    def lint_ruff_check_pass(self) -> bool:
        if not self.pr_head_matches_sync_head:
            return False
        return _check_passes(self.pr_check_conclusions, _is_lint_ruff_check_name)

    @property
    def acceptance_met(self) -> bool:
        if not self.readiness.ready_for_gate_evidence:
            return False
        if not self.pr_head_matches_sync_head:
            return False
        if self.qualifying_gate_run is None:
            return False
        if not self.summary_check_pass or not self.lint_ruff_check_pass:
            return False
        if self.sync_core_unattributed_summary_for_head:
            return False
        return not self.followup_issue_unattributed_summary_for_head


def token_from_env() -> str | None:
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return None


def _request_json(path: str, *, token: str | None = None) -> Any:
    payload, _headers = _request_json_with_headers(path, token=token)
    return payload


def _request_json_with_headers(
    path: str,
    *,
    token: str | None = None,
) -> tuple[Any, dict[str, str]]:
    if not path.startswith("/"):
        raise ValueError("GitHub API path must start with /")
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(GITHUB_API + path, headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        response_headers = {k.lower(): v for k, v in response.headers.items()}
        return json.load(response), response_headers


def _next_link_path(link_header: str | None) -> str | None:
    if not link_header:
        return None
    for fragment in link_header.split(","):
        if 'rel="next"' not in fragment:
            continue
        match = re.search(r"<([^>]+)>", fragment)
        if not match:
            continue
        url = match.group(1)
        if url.startswith(GITHUB_API):
            return url[len(GITHUB_API) :]
    return None


def ref_sha(repo: str, ref: str, *, token: str | None = None) -> str:
    encoded = quote(ref, safe="")
    payload = _request_json(f"/repos/{repo}/commits/{encoded}", token=token)
    return str(payload["sha"])


def compare_status(repo: str, base_sha: str, head_sha: str, *, token: str | None = None) -> str:
    payload = _request_json(
        f"/repos/{repo}/compare/{base_sha}...{head_sha}",
        token=token,
    )
    return str(payload.get("status") or "unknown")


def fix_commit_reachable_from_head(
    repo: str,
    fix_sha: str,
    head_sha: str,
    *,
    token: str | None = None,
) -> tuple[bool, str]:
    status = compare_status(repo, fix_sha, head_sha, token=token)
    reachable = status in {"ahead", "identical"}
    return reachable, status


def pyproject_has_sync_ruff_ignores(
    repo: str,
    ref: str,
    *,
    token: str | None = None,
) -> bool:
    try:
        ref_param = quote(ref, safe="")
        payload = _request_json(
            f"/repos/{repo}/contents/pyproject.toml?ref={ref_param}",
            token=token,
        )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise
    content_b64 = payload.get("content")
    if not isinstance(content_b64, str):
        return False
    raw = base64.b64decode(content_b64)
    data = tomllib.loads(raw.decode("utf-8"))
    lint = data.get("tool", {}).get("ruff", {}).get("lint", {})
    ignores = lint.get("per-file-ignores", {})
    if not isinstance(ignores, dict):
        return False
    for pattern in ("scripts/**", "tools/**"):
        entry = ignores.get(pattern)
        if not isinstance(entry, list):
            return False
        if "N806" not in entry or "N816" not in entry:
            return False
    return True


def assess_readiness(
    *,
    repo: str = DEFAULT_REPO,
    sync_branch: str = DEFAULT_SYNC_BRANCH,
    main_fix_sha: str = DEFAULT_MAIN_FIX_SHA,
    token: str | None = None,
) -> ReadinessReport:
    head_sha = ref_sha(repo, sync_branch, token=token)
    reachable, status = fix_commit_reachable_from_head(repo, main_fix_sha, head_sha, token=token)
    has_ignores = pyproject_has_sync_ruff_ignores(repo, head_sha, token=token)
    return ReadinessReport(
        repo=repo,
        sync_branch=sync_branch,
        sync_head_sha=head_sha,
        main_fix_sha=main_fix_sha,
        fix_commit_reachable=reachable,
        pyproject_has_per_file_ignores=has_ignores,
        compare_status=status,
    )


def _is_summary_check_name(name: str) -> bool:
    lowered = name.lower().strip()
    if lowered == "summary":
        return True
    # CI job names like ``python ci / summary`` — not ``python ci / logs summary``.
    return lowered.endswith("/ summary")


def _is_lint_ruff_check_name(name: str) -> bool:
    return "lint-ruff" in name.lower()


def _check_passes(conclusions: dict[str, str], matcher) -> bool:
    for name, conclusion in conclusions.items():
        if matcher(name) and conclusion == "success":
            return True
    return False


def list_gate_workflow_runs(
    repo: str,
    branch: str,
    *,
    token: str | None = None,
    limit: int = 3,
) -> list[dict[str, Any]]:
    per_page = max(1, min(limit, 30))
    path = (
        f"/repos/{repo}/actions/workflows/{GATE_WORKFLOW_FILE}/runs"
        f"?branch={quote(branch, safe='')}&per_page={per_page}"
    )
    payload = _request_json(path, token=token)
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        return []
    return [run for run in runs if isinstance(run, dict)]


def summary_job_conclusion(repo: str, run_id: int, *, token: str | None = None) -> str | None:
    payload = _request_json(f"/repos/{repo}/actions/runs/{run_id}/jobs", token=token)
    jobs = payload.get("jobs")
    if not isinstance(jobs, list):
        return None
    for job in jobs:
        if not isinstance(job, dict):
            continue
        if str(job.get("name") or "") == "summary":
            conclusion = job.get("conclusion")
            return str(conclusion) if conclusion is not None else None
    return None


def issue_is_open(repo: str, issue_number: int, *, token: str | None = None) -> bool:
    payload = _request_json(f"/repos/{repo}/issues/{issue_number}", token=token)
    state = payload.get("state")
    return isinstance(state, str) and state.lower() == "open"


def pr_head_sha(repo: str, pr_number: int, *, token: str | None = None) -> str:
    payload = _request_json(f"/repos/{repo}/pulls/{pr_number}", token=token)
    head = payload.get("head")
    if not isinstance(head, dict):
        raise ValueError(f"pull request {pr_number} missing head ref")
    sha = head.get("sha")
    if not isinstance(sha, str) or not sha:
        raise ValueError(f"pull request {pr_number} missing head sha")
    return sha


def _commit_status_conclusions(
    repo: str,
    head_sha: str,
    *,
    token: str | None = None,
) -> dict[str, str]:
    payload = _request_json(f"/repos/{repo}/commits/{head_sha}/status", token=token)
    statuses = payload.get("statuses")
    conclusions: dict[str, str] = {}
    if not isinstance(statuses, list):
        return conclusions
    for status in statuses:
        if not isinstance(status, dict):
            continue
        context = status.get("context")
        state = status.get("state")
        if not isinstance(context, str) or not isinstance(state, str):
            continue
        conclusions[context] = "success" if state == "success" else state
    return conclusions


def commit_check_conclusions(
    repo: str,
    head_sha: str,
    *,
    token: str | None = None,
) -> dict[str, str]:
    path = f"/repos/{repo}/commits/{head_sha}/check-runs?per_page=100"
    payload, headers = _request_json_with_headers(path, token=token)
    check_runs = payload.get("check_runs")
    conclusions: dict[str, str] = {}
    if isinstance(check_runs, list):
        for check in check_runs:
            if not isinstance(check, dict):
                continue
            name = check.get("name")
            conclusion = check.get("conclusion")
            if isinstance(name, str) and isinstance(conclusion, str):
                conclusions[name] = conclusion
    next_path = _next_link_path(headers.get("link"))
    while next_path:
        payload, headers = _request_json_with_headers(next_path, token=token)
        check_runs = payload.get("check_runs")
        if isinstance(check_runs, list):
            for check in check_runs:
                if not isinstance(check, dict):
                    continue
                name = check.get("name")
                conclusion = check.get("conclusion")
                if isinstance(name, str) and isinstance(conclusion, str):
                    conclusions[name] = conclusion
        next_path = _next_link_path(headers.get("link"))
    for context, conclusion in _commit_status_conclusions(repo, head_sha, token=token).items():
        if context not in conclusions:
            conclusions[context] = conclusion
    return conclusions


def pr_check_conclusions(
    repo: str,
    pr_number: int,
    *,
    expected_head_sha: str | None = None,
    token: str | None = None,
) -> dict[str, str]:
    head_sha = pr_head_sha(repo, pr_number, token=token)
    if expected_head_sha is not None and head_sha != expected_head_sha:
        return {}
    return commit_check_conclusions(repo, head_sha, token=token)


def iter_issue_comments(
    repo: str,
    issue_number: int,
    *,
    token: str | None = None,
) -> Iterator[dict[str, Any]]:
    path = f"/repos/{repo}/issues/{issue_number}/comments?per_page=100"
    while path:
        payload, headers = _request_json_with_headers(path, token=token)
        if not isinstance(payload, list):
            return
        for comment in payload:
            if isinstance(comment, dict):
                yield comment
        path = _next_link_path(headers.get("link"))


def _followup_handoff_finding(body: str, repo: str, pr_number: int, head_sha: str) -> bool | None:
    marker = SYNC_CORE_HANDOFF_MARKER_RE.search(body)
    if marker is None:
        return None
    fields = marker.group(1)
    prose = SYNC_CORE_HANDOFF_MARKER_RE.sub("", body)
    scope = SYNC_CORE_HANDOFF_SCOPE_RE.search(prose)
    pr = re.search(r"\bpr=(\S*)", fields)
    head = re.search(r"\bhead=(\S*)", fields)
    if pr is not None and pr.group(1) != str(pr_number):
        return None
    if (
        pr is None
        and scope is not None
        and (scope["repo"].lower() != repo.lower() or scope["pr"] != str(pr_number))
    ):
        return None
    scoped_sha = head.group(1) if head is not None else None
    if scoped_sha is None and scope is not None:
        scoped_sha = scope["head"]
    if scoped_sha is not None:
        marked_sha = scoped_sha.lower()
        if len(marked_sha) < 12 or not head_sha.lower().startswith(marked_sha):
            return None
    # An unscoped handoff applies to the finding tracked by the open follow-up issue.
    finding = SYNC_CORE_FINDING_RE.search(prose)
    return None if finding is None else finding.group("present") is not None


def sync_core_unattributed_summary_for_head(
    repo: str,
    pr_number: int,
    head_sha: str,
    *,
    token: str | None = None,
    comment_issue_number: int | None = None,
) -> bool:
    """Check the latest applicable Gate summary or follow-up handoff for a finding."""
    issue_number = pr_number if comment_issue_number is None else comment_issue_number
    head_prefix = head_sha[:12].lower()
    findings: list[tuple[str, bool]] = []
    for comment in iter_issue_comments(repo, issue_number, token=token):
        body = comment.get("body")
        if not isinstance(body, str):
            continue
        match = GATE_SUMMARY_MARKER_RE.search(body)
        if match is not None:
            if int(match.group(1)) != pr_number or match.group(2).lower() != head_prefix:
                continue
            message = body.lower()
            finding = "unattributed" in message and "summary" in message
        elif issue_number != pr_number:
            handoff_finding = _followup_handoff_finding(body, repo, pr_number, head_sha)
            if handoff_finding is None:
                continue
            finding = handoff_finding
        else:
            continue
        updated = comment.get("updated_at") or comment.get("created_at") or ""
        findings.append((str(updated), finding))
    return max(findings, key=lambda item: item[0], default=("", False))[1]


def collect_gate_run_evidence(
    repo: str,
    branch: str,
    main_fix_sha: str,
    *,
    token: str | None = None,
    limit: int = 3,
) -> tuple[GateRunEvidence, ...]:
    runs: list[GateRunEvidence] = []
    for run in list_gate_workflow_runs(repo, branch, token=token, limit=limit):
        run_id = run.get("id")
        head_sha = run.get("head_sha")
        conclusion = run.get("conclusion")
        if not isinstance(run_id, int) or not isinstance(head_sha, str):
            continue
        reachable, _ = fix_commit_reachable_from_head(
            repo,
            main_fix_sha,
            head_sha,
            token=token,
        )
        summary = summary_job_conclusion(repo, run_id, token=token)
        workflow_conclusion = str(conclusion) if conclusion is not None else None
        runs.append(
            GateRunEvidence(
                run_id=run_id,
                head_sha=head_sha,
                workflow_conclusion=workflow_conclusion,
                summary_job_conclusion=summary,
                fix_commit_on_head_ancestry=reachable,
            )
        )
    return tuple(runs)


def collect_evidence(
    *,
    repo: str = DEFAULT_REPO,
    sync_branch: str = DEFAULT_SYNC_BRANCH,
    sync_pr_number: int = DEFAULT_SYNC_PR_NUMBER,
    followup_issue_number: int = DEFAULT_FOLLOWUP_ISSUE_NUMBER,
    main_fix_sha: str = DEFAULT_MAIN_FIX_SHA,
    token: str | None = None,
    gate_run_limit: int = 3,
) -> EvidenceReport:
    readiness = assess_readiness(
        repo=repo,
        sync_branch=sync_branch,
        main_fix_sha=main_fix_sha,
        token=token,
    )
    gate_runs = collect_gate_run_evidence(
        repo,
        sync_branch,
        main_fix_sha,
        token=token,
        limit=gate_run_limit,
    )
    pr_head = pr_head_sha(repo, sync_pr_number, token=token)
    checks = (
        commit_check_conclusions(repo, pr_head, token=token)
        if pr_head == readiness.sync_head_sha
        else {}
    )
    unattributed = sync_core_unattributed_summary_for_head(
        repo,
        sync_pr_number,
        readiness.sync_head_sha,
        token=token,
    )
    followup_checked: int | None = None
    followup_unattributed = False
    if issue_is_open(repo, followup_issue_number, token=token):
        followup_checked = followup_issue_number
        followup_unattributed = sync_core_unattributed_summary_for_head(
            repo,
            sync_pr_number,
            readiness.sync_head_sha,
            token=token,
            comment_issue_number=followup_issue_number,
        )
    return EvidenceReport(
        readiness=readiness,
        gate_runs=gate_runs,
        pr_head_sha=pr_head,
        pr_check_conclusions=checks,
        sync_core_unattributed_summary_for_head=unattributed,
        followup_issue_number=followup_checked,
        followup_issue_unattributed_summary_for_head=followup_unattributed,
    )


def _evidence_to_json(report: EvidenceReport) -> dict[str, Any]:
    gate_runs = [
        {
            "run_id": run.run_id,
            "head_sha": run.head_sha,
            "workflow_conclusion": run.workflow_conclusion,
            "summary_job_conclusion": run.summary_job_conclusion,
            "fix_commit_on_head_ancestry": run.fix_commit_on_head_ancestry,
        }
        for run in report.gate_runs
    ]
    qualifying = report.qualifying_gate_run
    return {
        "ready_for_gate_evidence": report.readiness.ready_for_gate_evidence,
        "acceptance_met": report.acceptance_met,
        "readiness": {
            "sync_head_sha": report.readiness.sync_head_sha,
            "main_fix_sha": report.readiness.main_fix_sha,
            "fix_commit_reachable": report.readiness.fix_commit_reachable,
            "pyproject_has_per_file_ignores": report.readiness.pyproject_has_per_file_ignores,
            "compare_status": report.readiness.compare_status,
        },
        "gate_runs": gate_runs,
        "qualifying_gate_run_id": qualifying.run_id if qualifying else None,
        "pr_head_sha": report.pr_head_sha,
        "pr_head_matches_sync_head": report.pr_head_matches_sync_head,
        "pr_check_conclusions": report.pr_check_conclusions,
        "summary_check_pass": report.summary_check_pass,
        "lint_ruff_check_pass": report.lint_ruff_check_pass,
        "sync_core_unattributed_summary_for_head": report.sync_core_unattributed_summary_for_head,
        "followup_issue_number": report.followup_issue_number,
        "followup_issue_unattributed_summary_for_head": report.followup_issue_unattributed_summary_for_head,
    }


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check whether sync/workflows-delivery can pass Gate after PR #198.",
    )
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--sync-branch", default=DEFAULT_SYNC_BRANCH)
    parser.add_argument("--main-fix-sha", default=DEFAULT_MAIN_FIX_SHA)
    parser.add_argument("--pr-number", type=int, default=DEFAULT_SYNC_PR_NUMBER)
    parser.add_argument(
        "--followup-issue",
        type=int,
        default=DEFAULT_FOLLOWUP_ISSUE_NUMBER,
        help="When open, scan this issue for Gate summaries and sync-core handoff findings.",
    )
    parser.add_argument(
        "--evidence",
        action="store_true",
        help="Collect Gate runs, PR checks, and sync-core comment signals (issues #200/#203).",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)
    token = token_from_env()
    if args.evidence:
        evidence = collect_evidence(
            repo=args.repo,
            sync_branch=args.sync_branch,
            sync_pr_number=args.pr_number,
            followup_issue_number=args.followup_issue,
            main_fix_sha=args.main_fix_sha,
            token=token,
        )
        if args.json:
            print(json.dumps(_evidence_to_json(evidence), indent=2))
        else:
            readiness = evidence.readiness
            print(
                f"repo={readiness.repo} branch={readiness.sync_branch} head={readiness.sync_head_sha[:12]}"
            )
            print(f"ready_for_gate_evidence={readiness.ready_for_gate_evidence}")
            print(f"acceptance_met={evidence.acceptance_met}")
            for run in evidence.gate_runs:
                print(
                    "gate_run "
                    f"id={run.run_id} head={run.head_sha[:12]} "
                    f"workflow={run.workflow_conclusion} summary_job={run.summary_job_conclusion} "
                    f"fix_on_head={run.fix_commit_on_head_ancestry}"
                )
            print(
                f"pr_head={evidence.pr_head_sha[:12]} "
                f"pr_head_matches_sync_head={evidence.pr_head_matches_sync_head}"
            )
            print(f"summary_check_pass={evidence.summary_check_pass}")
            print(f"lint_ruff_check_pass={evidence.lint_ruff_check_pass}")
            print(
                "sync_core_unattributed_summary_for_head="
                f"{evidence.sync_core_unattributed_summary_for_head}"
            )
            print(f"followup_issue_number={evidence.followup_issue_number}")
            print(
                "followup_issue_unattributed_summary_for_head="
                f"{evidence.followup_issue_unattributed_summary_for_head}"
            )
        if not evidence.readiness.ready_for_gate_evidence:
            return 2
        return 0 if evidence.acceptance_met else 1

    report = assess_readiness(
        repo=args.repo,
        sync_branch=args.sync_branch,
        main_fix_sha=args.main_fix_sha,
        token=token,
    )
    if args.json:
        print(
            json.dumps(
                {
                    "ready": report.ready_for_gate_evidence,
                    "sync_head_sha": report.sync_head_sha,
                    "main_fix_sha": report.main_fix_sha,
                    "fix_commit_reachable": report.fix_commit_reachable,
                    "pyproject_has_per_file_ignores": report.pyproject_has_per_file_ignores,
                    "compare_status": report.compare_status,
                },
                indent=2,
            )
        )
    else:
        print(f"repo={report.repo} branch={report.sync_branch} head={report.sync_head_sha[:12]}")
        print(f"main_fix={report.main_fix_sha} compare_status={report.compare_status}")
        print(f"fix_commit_reachable={report.fix_commit_reachable}")
        print(f"pyproject_has_per_file_ignores={report.pyproject_has_per_file_ignores}")
        print(f"ready_for_gate_evidence={report.ready_for_gate_evidence}")
    return 0 if report.ready_for_gate_evidence else 1


if __name__ == "__main__":
    sys.exit(_main())
