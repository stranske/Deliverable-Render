<!-- bootstrap for cursor on issue #200 run:48300251577-1 -->

## Blocker (2026-12-09)

`scripts/sync_delivery_ruff_gate_readiness.py --evidence` (exit 2) still reports
`ready_for_gate_evidence=False`: `sync/workflows-delivery` head `7b4343b458da` is **diverged**
from main fix `91f40e5` and lacks `[tool.ruff.lint.per-file-ignores]` on that branch.
Live PR #196 checks: Gate `summary` and `python ci / lint-ruff` are **failure** (do not treat
`python ci / logs summary` as Gate summary). Per issue #200 park triage, do **not** merge main
into the sync branch; wait for Maint 68 promote / Maint 71 re-seal on PR #196, then re-run
`python scripts/sync_delivery_ruff_gate_readiness.py --evidence` (exit 0 when acceptance is met).
