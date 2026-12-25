"""Regression coverage for assertion-removal detection across helper syncs."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import check_deliberate_break
from scripts.check_deliberate_break import (
    _assertion_diff_lines,
    _parse_pytest_node_from_named_line,
    parse_deliberate_break_spec,
)

OLD = "assert validate_store(without_page).valid  # validator allows document-only citations"
NEW = "assert not validate_store(without_page).valid"


def test_parse_pytest_node_helper_is_exported_from_synced_script() -> None:
    """Consumer tests import this symbol; regression for predicted Workflows sync ImportError."""

    import scripts.check_deliberate_break as mod

    assert hasattr(mod, "_parse_pytest_node_from_named_line")
    assert callable(mod._parse_pytest_node_from_named_line)


def test_fallback_marker_returns_none_when_split_test_name_missing() -> None:
    """Named test cites a file path but no resolvable test name."""

    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/foo/test_bar.py` passes.
- [x] Deliberate-break: break `src/pkg/module.py`, revert, verify named test fails.
"""
    assert parse_deliberate_break_spec(markdown) is None


def test_named_test_line_with_pytest_node_id_is_not_confused_with_force_flag() -> None:
    named = (
        "- [x] Named test: `tests/store/test_communication_render_profile.py::"
        "test_duplicate_store_option_rejected_without_overwriting_output` exits with "
        "status `2` even with `--force`."
    )
    assert _parse_pytest_node_from_named_line(named) == (
        "tests/store/test_communication_render_profile.py",
        "test_duplicate_store_option_rejected_without_overwriting_output",
    )


def test_deliberate_break_helper_collects_without_import_error() -> None:
    """Regression: module imports must succeed during pytest collection (no ImportError)."""

    repo_root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "tests/test_deliberate_break_helper.py",
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, combined
    assert "ImportError" not in combined
    assert "_parse_pytest_node_from_named_line" in combined or "test_named_test_line" in combined


def test_check_deliberate_break_script_is_mypy_clean() -> None:
    """Regression: _fallback_marker else-branch must not assign str | None to a str binding."""

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "scripts/check_deliberate_break.py",
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_fallback_marker_parses_split_test_file_and_test_name() -> None:
    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/foo/test_bar.py` with `test_example` passes.
- [x] Deliberate-break: break `src/pkg/module.py`, revert, verify named test fails.
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id == "tests/foo/test_bar.py::test_example"
    assert spec.break_file == "src/pkg/module.py"


def test_issue_242_acceptance_prose_parses_deliberate_break_fallback() -> None:
    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/store/test_communication_render_profile.py::test_duplicate_store_option_rejected_without_overwriting_output` asserts duplicate `--store` rejection even with `--force`.
- [x] Deliberate-break and revert: restore default argparse store behavior for --store in `src/deliverable_render/cli/render_html.py:16`, verify the named test fails, and revert.
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id.endswith(
        "::test_duplicate_store_option_rejected_without_overwriting_output"
    )
    assert spec.break_file == "src/deliverable_render/cli/render_html.py"


def test_assertion_replacement_is_reported_in_same_or_different_hunk() -> None:
    diff = f"@@ -1 +1 @@\n-{OLD}\n+{NEW}\n"
    assert list(_assertion_diff_lines(diff)) == [f"-{OLD}"]

    split = f"@@ -1 +1 @@\n-{OLD}\n@@ -8 +8 @@\n+{NEW}\n"
    assert list(_assertion_diff_lines(split)) == [f"-{OLD}"]


def test_replacement_cannot_cover_duplicate_assertion_removals() -> None:
    diff = f"@@ -1,2 +1 @@\n-{OLD}\n-{OLD}\n+{NEW}\n"
    assert list(_assertion_diff_lines(diff)) == [f"-{OLD}", f"-{OLD}"]


def test_unmatched_pr_metadata_has_no_assertion_exception(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    diff = f"@@ -1 +1 @@\n-{OLD}\n+{NEW}\n"
    monkeypatch.setenv("GITHUB_REPOSITORY", "stranske/Deliverable-Render")
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        lambda args, cwd: (
            SimpleNamespace(stdout="M\ttests/store/test_communication_render_profile.py\n")
            if "--name-status" in args
            else SimpleNamespace(stdout=diff)
        ),
    )
    removed = check_deliberate_break._changed_assertions(
        "base",
        "head",
        "tests/store/test_communication_render_profile.py",
        tmp_path,
        "<!-- meta:issue:999 -->",
    )
    assert removed == [f"-{OLD}"]
