<!-- bootstrap for cursor on issue #255 run:51788854165-1 -->

## Task reconciliation (2026-12-25)

Prior commits added `.github/upstream-patches/workflows-pr6196-check-deliberate-break.patch`,
`tests/test_workflows_upstream_deliberate_break_patch.py`, and `test_workflows_consumer_helper_exec_loader_matches_module`.
No PR task checkbox is complete yet: Workflows `main` is still smaller than DR `scripts/check_deliberate_break.py`
(byte parity fails), so `test_check_deliberate_break_workflows_sync.py` must keep `xfail` until sync after upstream merge.
