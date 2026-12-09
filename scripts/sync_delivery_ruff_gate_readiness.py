"""Read-only checks for issue #200: sync branch Gate prerequisite after PR #198."""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

GITHUB_API = "https://api.github.com"
DEFAULT_REPO = "stranske/Deliverable-Render"
DEFAULT_SYNC_BRANCH = "sync/workflows-delivery"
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


def _request_json(path: str, *, token: str | None = None) -> Any:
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
        return json.load(response)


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
    main_fix_sha: str = "91f40e5b9d39",
    token: str | None = None,
) -> ReadinessReport:
    head_sha = ref_sha(repo, sync_branch, token=token)
    reachable, status = fix_commit_reachable_from_head(repo, main_fix_sha, head_sha, token=token)
    has_ignores = pyproject_has_sync_ruff_ignores(repo, sync_branch, token=token)
    return ReadinessReport(
        repo=repo,
        sync_branch=sync_branch,
        sync_head_sha=head_sha,
        main_fix_sha=main_fix_sha,
        fix_commit_reachable=reachable,
        pyproject_has_per_file_ignores=has_ignores,
        compare_status=status,
    )


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check whether sync/workflows-delivery can pass Gate after PR #198.",
    )
    parser.add_argument("--repo", default=DEFAULT_REPO)
    parser.add_argument("--sync-branch", default=DEFAULT_SYNC_BRANCH)
    parser.add_argument("--main-fix-sha", default="91f40e5b9d39")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON")
    args = parser.parse_args(argv)
    token = None  # public repo; optional GH_TOKEN for higher rate limits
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
