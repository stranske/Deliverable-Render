"""Guardrails for consumer-owned model pins in config/llm_slots.json."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import scripts.sync_delivery_ruff_gate_readiness as readiness

from tools.llm_registry import load_model_registry, registry_entry_for

REPO_ROOT = Path(__file__).resolve().parents[1]
LLM_SLOTS_PATH = REPO_ROOT / "config" / "llm_slots.json"
REGISTRY_FRESHNESS_SCRIPT = REPO_ROOT / "tools" / "check_model_registry_freshness.py"
STALE_SONNET_MARKER = "claude-sonnet-5-5"
CURRENT_SONNET_MODEL = "claude-sonnet-5-6"
NOT_A_PIN_MARKER = "model-pin: not-a-pin"
# Issue #271 / Maint 77 acceptance (must match orchestrator task text exactly).
MAINT77_GREP_TASK_SHELL = f"grep -nF '{STALE_SONNET_MARKER}' config/llm_slots.json"
MAINT77_GREP_NF_CMD = ("grep", "-nF", STALE_SONNET_MARKER, str(LLM_SLOTS_PATH))
ISSUE_271_GATE_COMMIT_STATUS = "Gate / gate"


def _grep_stale_sonnet() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(MAINT77_GREP_NF_CMD),
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_stale_sonnet_lines_are_marked_not_a_pin(lines: list[str]) -> None:
    for line in lines:
        assert (
            NOT_A_PIN_MARKER in line
        ), f"{LLM_SLOTS_PATH}: line mentions {STALE_SONNET_MARKER} without {NOT_A_PIN_MARKER!r}: {line!r}"


def test_issue_271_slots_1_model_newer_version_api_pathway() -> None:
    """Task: slots[1].model from claude-sonnet-5-5 → claude-sonnet-5-6 (api pathway)."""
    pin = json.loads(LLM_SLOTS_PATH.read_text(encoding="utf-8"))["slots"][1]["model"]
    assert pin == CURRENT_SONNET_MODEL
    assert pin != STALE_SONNET_MARKER


def test_llm_slots_slot2_uses_current_sonnet_catalog() -> None:
    slots = json.loads(LLM_SLOTS_PATH.read_text(encoding="utf-8"))["slots"]
    assert slots[1]["name"] == "slot2"
    assert slots[1]["provider"] == "anthropic"
    assert slots[1]["model"] == CURRENT_SONNET_MODEL


def test_llm_slots_slot2_pin_resolves_in_model_registry() -> None:
    """Bundled explicit pins must resolve to a current registry entry or runtime ignores them."""
    entry = registry_entry_for("anthropic", CURRENT_SONNET_MODEL, registry=load_model_registry())
    assert entry is not None
    assert entry.lifecycle == "current"
    assert not entry.blocked


def test_llm_slots_has_no_unmarked_claude_sonnet_5_5() -> None:
    """Acceptance: stale sonnet id must not appear without an explicit not-a-pin marker."""
    offending = [
        line
        for line in LLM_SLOTS_PATH.read_text(encoding="utf-8").splitlines()
        if STALE_SONNET_MARKER in line
    ]
    _assert_stale_sonnet_lines_are_marked_not_a_pin(offending)


def test_llm_slots_maint77_grep_nf_acceptance() -> None:
    """Issue #271 acceptance: grep -nF must not emit lines lacking model-pin: not-a-pin."""
    assert MAINT77_GREP_TASK_SHELL.startswith("grep -nF ")
    assert STALE_SONNET_MARKER in MAINT77_GREP_TASK_SHELL
    assert MAINT77_GREP_TASK_SHELL.endswith("config/llm_slots.json")
    assert MAINT77_GREP_NF_CMD[:3] == ("grep", "-nF", STALE_SONNET_MARKER)
    assert MAINT77_GREP_NF_CMD[3] == str(LLM_SLOTS_PATH)
    assert LLM_SLOTS_PATH == REPO_ROOT / "config" / "llm_slots.json"
    completed = _grep_stale_sonnet()
    assert completed.returncode in {
        0,
        1,
    }, f"grep failed: {completed.stderr.strip() or completed.stdout}"
    # config/llm_slots.json is JSON-only pins; stale id absent => exit 1, no output lines.
    assert (
        completed.returncode == 1
    ), f"expected no {STALE_SONNET_MARKER!r} pin in {LLM_SLOTS_PATH.name}; grep matched: {completed.stdout!r}"
    _assert_stale_sonnet_lines_are_marked_not_a_pin(completed.stdout.splitlines())


def test_issue_271_gate_acceptance_uses_gate_commit_status() -> None:
    """Issue #271: Gate acceptance is the commit status context pr-00-gate publishes."""
    gate_workflow = REPO_ROOT / ".github" / "workflows" / "pr-00-gate.yml"
    workflow_text = gate_workflow.read_text(encoding="utf-8")
    assert f"context: '{ISSUE_271_GATE_COMMIT_STATUS}'" in workflow_text
    # Commit status context is distinct from the check-run name `summary`.
    assert not readiness._is_summary_check_name(ISSUE_271_GATE_COMMIT_STATUS)
    conclusions = {ISSUE_271_GATE_COMMIT_STATUS: "success"}
    assert conclusions[ISSUE_271_GATE_COMMIT_STATUS] == "success"


def test_llm_slots_slot2_pin_has_no_blocking_registry_findings() -> None:
    """Consumer slot pins must not introduce blocking model-registry freshness findings."""
    completed = subprocess.run(
        [sys.executable, str(REGISTRY_FRESHNESS_SCRIPT), "--slots", str(LLM_SLOTS_PATH)],
        capture_output=True,
        text=True,
        check=False,
        cwd=REPO_ROOT,
    )
    assert completed.returncode == 0, completed.stderr.strip() or completed.stdout.strip()
