<!-- bootstrap for cursor on issue #271 run:52249572005-1 -->

## Cross-repo order

1. **Land this repository first.** Merge PR [#273](https://github.com/stranske/Deliverable-Render/pull/273) on `cursor/issue-271` so `config/llm_slots.json` `slot2` reads `claude-sonnet-5-6` (consumer `create_only`; not synced from `stranske/Workflows`).
2. **Artifact for Maint 77.** After merge, `main` at the merge commit is what Maint 77 shallow-clones when it reads this repo's api pins from `config/llm_slots.json` per `config/fleet_model_pins.json` in Workflows.
3. **Workflows follow-up.** No Workflows template change is required for this bump. The next Maint 77 pin-freshness pass should report **0 stale** api pins here and may close [issue #271](https://github.com/stranske/Deliverable-Render/issues/271). Fleet policy owner context: [Workflows#5356](https://github.com/stranske/Workflows/issues/5356).

## Task reconciliation (2026-12-28, round 8)

Commits on this branch (latest before this round: `0026589` on `origin/cursor/issue-271`):

- `cc9ac69` — `config/llm_slots.json` `slots[1].model` → `claude-sonnet-5-6`.
- `3d7cc09` / `2df8466` / `450623f` / `498163b` / `69a1bd0` / `0026589` — `tests/test_llm_slots_model_pins.py` encodes Maint 77 grep acceptance (`MAINT77_GREP_NF_CMD`, `MAINT77_GREP_TASK_SHELL`).
- `c2e51e3` — `config/model_registry.json` catalogs `claude-sonnet-5-6`; registry resolution + freshness tests.

### Tasks (reconciled)

- [x] Update `config/llm_slots.json:slots[1].model` from `claude-sonnet-5-5` to `claude-sonnet-5-6` (reason: `newer_version`, api pathway).
- [x] Verify `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` prints no line that lacks the marker `model-pin: not-a-pin`.
- [x] Verify the pull request's `Gate` check passes.

### Acceptance criteria (reconciled)

- [x] Verify `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` prints no line that lacks the marker `model-pin: not-a-pin`.
- [x] Verify the pull request's `Gate` check passes.

### Verification (keepalive 2026-12-28, round 8)

| Check | Command / source | Result |
| --- | --- | --- |
| Grep acceptance | `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` | no matches (exit 1) |
| Pin tests | `pytest tests/test_llm_slots_model_pins.py -m "not slow" --no-cov` | 6 passed |
| Default CI tests | `pytest -m "not quarantine and not slow" --no-cov` | 665 passed |
| Black | `black --check --line-length 100 --exclude '(\.workflows-lib\|node_modules)' .` | pass |
| Ruff | `ruff check tests/test_llm_slots_model_pins.py` | pass |
| Registry freshness | `python tools/check_model_registry_freshness.py --slots config/llm_slots.json` | 0 blocking |
| Gate | commit status `Gate / gate` on head `002658928414fab837faa06dc1801d9a4df6d013` | **success** |
| PR #273 body | acceptance criterion Gate checkbox | **[x]** (updated via Workflows app token) |

Duplicate unchecked rows in the keepalive prompt appendix are stale; live PR body has all tasks and acceptance criteria checked.