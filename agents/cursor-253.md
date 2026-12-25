<!-- bootstrap for cursor on issue #253 run:51759160987-1 -->

## Cross-repo order

1. Merge a **full** `scripts/check_deliberate_break.py` upstream into `stranske/Workflows` `main` (open PR [#6196](https://github.com/stranske/Workflows/pull/6196) covers pytest-node parsing only; Deliverable-Render `main` also carries `_fallback_named_test_line`, tamper-check kwargs, and related helpers that must land in Workflows before exact sync).
2. Run the Workflows `tests/scripts/test_check_deliberate_break.py` suite after updating `_load_consumer_deliberate_break_helpers` to exec from `_PYTEST_NODE_IN_BACKTICKS_RE` and after fixing tamper monkeypatch lambdas to accept `**_kwargs`.
3. Sync `scripts/check_deliberate_break.py` in this repo from `stranske/Workflows` `main` (no local edits). Record the merged Workflows commit SHA in the PR body.
4. `tests/test_check_deliberate_break_workflows_sync.py` should xpass once step 3 is satisfied.
