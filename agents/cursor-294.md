<!-- bootstrap for cursor on issue #294 run:52887643981-1 -->

## Task reconciliation (2026-12-31)

Implementation on `cursor/issue-294` (commits `80173be`, `9b58081`): `_can_exempt` rejects relocation tamper; regression tests
`test_tamper_check_reports_assertion_relocated_to_new_deliberate_break_test` and
`test_tamper_check_reports_assertion_relocated_with_dummy_replacement`.

**PR tasks (4/4):** implementation, relocation regressions, and acceptance pytest all verified on branch.

### Verification (2026-12-31 keepalive, round 9)

- `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov`: **34 passed** (relocation regressions included).
- Deliberate-break: `_can_exempt` forced to `return True` → `pytest … -k relocated`: **2 failed**; script restored → **34 passed**.
- `black` / `ruff` / `mypy` on `scripts/check_deliberate_break.py` and `tests/test_deliberate_break_helper.py`: pass.

### Verification (2026-12-31 keepalive, round 8)

- `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov`: **34 passed** (includes #294 relocation regressions + `-k relocated` selector guard).
- Deliberate-break: `_can_exempt` relocation guard disabled → `pytest … -k relocated`: **2 failed**; script restored → **34 passed**.
- `ruff check scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.
- `mypy scripts/check_deliberate_break.py`: pass.
- `black --check --line-length 100 --exclude '(\.workflows-lib|node_modules)' scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.

### Verification (2026-12-31 keepalive, round 7)

- `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov`: **33 passed** (includes both #294 relocation regressions).
- Deliberate-break: `_can_exempt` forced to `return True` → `pytest … -k relocated`: **2 failed**; script restored → **33 passed**.
- `ruff check scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.
- `mypy scripts/check_deliberate_break.py`: pass.
- `black --check --line-length 100 --exclude '(\.workflows-lib|node_modules)' scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.

All PR tasks and acceptance criteria for #294 verified on branch (pytest + deliberate-break + lint).

### Verification (2026-12-31 keepalive, round 6)

- `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov`: **33 passed** (includes both #294 relocation regressions).
- `ruff check scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.
- `mypy scripts/check_deliberate_break.py`: pass.
- `black --check --line-length 100 --exclude '(\.workflows-lib|node_modules)' scripts/check_deliberate_break.py tests/test_deliberate_break_helper.py`: pass.

PR #295 auto-status checkboxes still depend on automation with `pull_requests: write` (this runner token is read-only).