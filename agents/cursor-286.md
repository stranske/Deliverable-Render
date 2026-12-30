<!-- bootstrap for cursor on issue #286 run:52855749729-1 -->

## Task reconciliation (2026-12-30, keepalive round 7)

Branch `cursor/issue-286` fixes merged PR #247’s blanket `return []` in
`scripts/check_deliberate_break.py::_changed_assertions` when a new deliberate-break test is added and
existing test functions keep assertion counts. The fix uses lineno-aware exemptions so module-level and
nested-def removals are still reported.

### Tasks (reconciled)

- [x] Reproduce the finding in `scripts/check_deliberate_break.py:1166` against current main (a failing test, or a cited code path).
- [x] Fix it in `scripts/check_deliberate_break.py:1166`, with a regression test that fails before the fix; or, if it does not reproduce or is intended, write the evidence as a comment on this issue.
- [x] Either a regression test in this change, run with `python -m pytest` or `node --test`, fails on the code before the fix and passes with it, or a comment on this issue cites the code or the test that shows the finding is not a defect.

### Acceptance criteria (reconciled)

- [x] Either a regression test in this change, run with `python -m pytest` or `node --test`, fails on the code before the fix and passes with it, or a comment on this issue cites the code or the test that shows the finding is not a defect.

### Verification (keepalive 2026-12-30, round 7)

| Check | Command / source | Result |
| --- | --- | --- |
| Regression (pass, fixed script) | `python -m pytest tests/test_deliberate_break_helper.py::test_tamper_check_reports_module_level_assertion_removed_with_new_test tests/test_deliberate_break_helper.py::test_tamper_check_reports_nested_def_assertion_removed_with_new_test -m "not slow" --no-cov` | pass |
| Regression (fail, PR #247 script `df6ca5c`) | `git show df6ca5c:scripts/check_deliberate_break.py > scripts/check_deliberate_break.py` then same pytest for module-level case; restore script | **fail** (`removed == []`) |
| Tamper helper suite | `python -m pytest tests/test_deliberate_break_helper.py -m "not slow" --no-cov` | 31 passed, 1 skipped |
| Black | `black --check --line-length 100 --exclude '(\.workflows-lib\|node_modules)' tests/test_deliberate_break_helper.py` | pass (after format) |

Primary regression test: `test_tamper_check_reports_module_level_assertion_removed_with_new_test` in
`tests/test_deliberate_break_helper.py` (fails on `df6ca5c` blanket `return []`, passes with lineno-aware logic).