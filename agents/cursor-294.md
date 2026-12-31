<!-- bootstrap for cursor on issue #294 run:52887643981-1 -->

## Task reconciliation (2026-12-31)

Implementation on `cursor/issue-294` (commits `80173be`, `9b58081`): `_can_exempt` rejects relocation tamper; regression tests
`test_tamper_check_reports_assertion_relocated_to_new_deliberate_break_test` and
`test_tamper_check_reports_assertion_relocated_with_dummy_replacement`.

### Verification (2026-12-31 keepalive, round 6)

- `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov`: **33 passed** (includes both #294 relocation regressions).
- `ruff check scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.
- `mypy scripts/check_deliberate_break.py`: pass.
- `black --check --line-length 100 --exclude '(\.workflows-lib|node_modules)' scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.

All PR tasks and acceptance criteria for #294 verified on branch (pytest + lint). PR #295 auto-status acceptance checkbox
still unchecked in GitHub until automation with `pull_requests: write` updates the body (this runner token is read-only).