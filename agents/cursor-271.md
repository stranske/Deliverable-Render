<!-- bootstrap for cursor on issue #271 run:52249572005-1 -->

## Cross-repo order

1. **Land this repository first.** Merge PR [#273](https://github.com/stranske/Deliverable-Render/pull/273) on `cursor/issue-271` so `config/llm_slots.json` `slot2` reads `claude-sonnet-5-6` (consumer `create_only`; not synced from `stranske/Workflows`).
2. **Artifact for Maint 77.** After merge, `main` at the merge commit is what Maint 77 shallow-clones when it reads this repo's api pins from `config/llm_slots.json` per `config/fleet_model_pins.json` in Workflows.
3. **Workflows follow-up.** No Workflows template change is required for this bump. The next Maint 77 pin-freshness pass should report **0 stale** api pins here and may close [issue #271](https://github.com/stranske/Deliverable-Render/issues/271). Fleet policy owner context: [Workflows#5356](https://github.com/stranske/Workflows/issues/5356).

## Task reconciliation (2026-12-28)

Commits on this branch:

- `cc9ac69` — `config/llm_slots.json` `slots[1].model` → `claude-sonnet-5-6`.
- `3d7cc09` — `tests/test_llm_slots_model_pins.py` encodes Maint 77 grep acceptance.
- `2df8466` — subprocess `grep -nF` acceptance test for issue #271.
- `c2e51e3` — `config/model_registry.json` catalogs `claude-sonnet-5-6`; registry resolution + freshness tests.

### Tasks (reconciled)

- [x] Update `config/llm_slots.json:slots[1].model` from `claude-sonnet-5-5` to `claude-sonnet-5-6` (reason: `newer_version`, api pathway).
- [x] Verify `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` prints no line that lacks the marker `model-pin: not-a-pin`.
- [x] Verify the pull request's `Gate` check passes.

### Acceptance criteria (reconciled)

- [x] Verify `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` prints no line that lacks the marker `model-pin: not-a-pin`.
- [x] Verify the pull request's `Gate` check passes (PR body checkbox: orchestrator should mark `[x]` when head is green).

### Verification (keepalive 2026-12-28, round 4)

| Check | Command / source | Result |
| --- | --- | --- |
| Grep acceptance | `grep -nF 'claude-sonnet-5-5' config/llm_slots.json` | no matches (exit 1) |
| Pin tests | `pytest tests/test_llm_slots_model_pins.py -m "not slow" --no-cov` | 5 passed |
| Black | `black --check --line-length 100 --exclude '(\.workflows-lib\|node_modules)' tests/test_llm_slots_model_pins.py` | pass |
| Ruff | `ruff check tests/test_llm_slots_model_pins.py` | pass |
| Mypy | `mypy tests/test_llm_slots_model_pins.py` | pass |
| Registry freshness | `python tools/check_model_registry_freshness.py --slots config/llm_slots.json` | 0 blocking |
| Deliberate-break gate | PR #273 body has no deliberate-break marker | SKIPPED |
| Gate / gate | head `c2e51e3869a92d85389bcb3ce351e8f3ce2c6ef5` statuses API | **success** |

**PR #273 body patch (orchestrator):** in `<!-- auto-status-summary -->`, set Acceptance criteria Gate checkbox to `[x]` (verified green on head `c2e51e3`). Full-issue `<details>` task list is stale vs. shipped code; optional cleanup only.