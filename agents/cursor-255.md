<!-- bootstrap for cursor on issue #255 run:51788854165-1 -->

## Task reconciliation (2026-12-25)

Prior commits added `.github/upstream-patches/workflows-pr6196-check-deliberate-break.patch`,
`tests/test_workflows_upstream_deliberate_break_patch.py`, and `test_workflows_consumer_helper_exec_loader_matches_module`.
No PR task checkbox is complete yet: Workflows `main` is still smaller than DR `scripts/check_deliberate_break.py`
(byte parity fails), so `test_check_deliberate_break_workflows_sync.py` must keep `xfail` until sync after upstream merge.

### Verification (2026-12-25 keepalive)

- `test_workflows_pr6196_patch_applies_to_main_and_matches_local_script`: pass (includes consumer template path).
- `test_workflows_pr6196_patch_passes_deliberate_break_pytest` (slow, ~100s): pass on fresh `Workflows` clone + `git apply`.
- `pytest tests/test_deliberate_break_helper.py tests/test_check_deliberate_break_workflows_sync.py -m 'not slow' --no-cov`: 26 passed, 1 xfailed.
- `mypy scripts/check_deliberate_break.py`: pass.
- Byte parity one-liner: **fail** (`54154` vs `46557` bytes on Workflows `main`).

Blocked: tasks 1–4 and xfail removal require `stranske/Workflows#6196` successor applying
`.github/upstream-patches/workflows-pr6196-check-deliberate-break.patch` on `main`, then DR exact sync.
