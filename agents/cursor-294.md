<!-- bootstrap for cursor on issue #294 run:52887643981-1 -->

## Closer resolution for PR #295 review threads (2026-12-31)

- **Nested `def` inside compound statements (`PRRT_kwDOUOpIZ87KwMoC`, commit `8e9f653`):** Updated `_function_direct_body_contains` in `scripts/check_deliberate_break.py` to subtract line ranges of nested `ast.FunctionDef`/`ast.AsyncFunctionDef` nodes at every depth via `_nested_def_line_ranges`, while continuing to match direct-body statements inside `if`/`with` blocks. Covered by `test_tamper_check_does_not_treat_nested_if_helper_as_deliberate_test_relocation` in `tests/test_deliberate_break_helper.py`.
- **Genuine same-function replacement vs. dummy replacement (`PRRT_kwDOUOpIZ87KwMoE`, commit `82fc6ab`):** Updated `_can_exempt` in `scripts/check_deliberate_break.py` to check `_source_function_has_genuine_replacement` using `lineno_map` + `_test_function_line_ranges` and AST comparison of direct-body non-trivial assertions on HEAD vs. base. Constant-only assertions (`assert True`, `assert False`, `assert 1 == 1`, etc.), syntactic self-comparisons (`assert x == x`), and nested-def additions are treated as non-replacements; pure relocations and dummy replacements remain reported while genuine same-function updates (e.g., `status_code == 200` → `== 404` when `== 200` also appears in the new deliberate test) are exempted. Covered by `test_tamper_check_exempts_genuine_same_function_replacement_when_old_line_copied_to_new_test` alongside `test_tamper_check_reports_assertion_relocated_with_dummy_replacement`.
- **Comment-only retained assertions & diff-alignment-independent AST relocation (`PRRT_kwDOUOpIZ87KxSSC`, `PRRT_kwDOUOpIZ87KxSSE`):** Updated `_source_function_preserves_or_replaces_assertions` to exempt when `gained >= lost` (recognizing comment-only edits where `lost == 0` while failing closed on unparseable/missing functions), and added `_ast_relocated_assertions` in `_changed_assertions` so relocations placed above the source test are caught even when Git diff alignment emits no `-` assertion line. Covered by `test_tamper_check_exempts_comment_only_edit_when_old_line_copied_to_new_test` and `test_tamper_check_reports_relocation_above_source_test_without_removed_diff_line`.
- **Verification:** `python -m pytest tests/test_deliberate_break_helper.py -m 'not slow' --no-cov` (**38 passed**), `ruff check`, `ruff format --check`, `black --check --line-length 100`, and `mypy scripts/check_deliberate_break.py` all pass. Deliberate breaks confirmed: reverting `scripts/check_deliberate_break.py` to `8113ff9` fails all four new regressions; reverting to `e6f5ef0` fails both follow-up regressions (comment-only edit + above-source relocation).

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