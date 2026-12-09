<!-- bootstrap for cursor on issue #203 run:48325340994-1 -->

## Live verification (2026-12-09)

Park triage claimed the external re-seal condition might hold; a live run on this branch disagrees.

Command: `python scripts/sync_delivery_ruff_gate_readiness.py --evidence --json` (unauthenticated GitHub API)

| Signal | Result |
|--------|--------|
| PR #196 head (`sync/workflows-delivery`) | `7b4343b458da` |
| `91f40e5b9d39` reachable on sync head | **no** (`compare_status=diverged`) |
| `pyproject.toml` per-file-ignores on sync branch | **no** |
| `ready_for_gate_evidence` | **false** (exit 2) |
| Latest Gate run on sync head | workflow **failure**, summary job **failure** |
| `gh pr checks` equivalents (`summary`, `lint-ruff`) | **failure** |
| Gate-summary comment for current head | present; no `unattributed`/`summary` finding |

**Blocker:** Tasks 1–3 and acceptance criteria remain blocked until Maint 68/71 re-seals PR #196 so `sync/workflows-delivery` includes `91f40e5b9d39` and Gate is green on that exact head.

**This PR:** Hardens `scripts/sync_delivery_ruff_gate_readiness.py` (commit-status merge, paginated checks, latest gate-summary comment only, qualifying Gate run must match sync head) so acceptance can be judged reliably once the sync branch is fixed.