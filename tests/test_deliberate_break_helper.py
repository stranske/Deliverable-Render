"""Regression coverage for assertion-removal detection across helper syncs."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from scripts import check_deliberate_break
from scripts.check_deliberate_break import (
    _acceptance_criteria,
    _assertion_diff_lines,
    _extract_fallback_test_name,
    _fallback_marker,
    _fallback_named_test_line,
    _parse_pytest_node_id_in_backticks,
    parse_deliberate_break_spec,
)

OLD = "assert validate_store(without_page).valid  # validator allows document-only citations"
NEW = "assert not validate_store(without_page).valid"


def test_fallback_marker_returns_none_when_split_test_name_missing() -> None:
    """Named test cites a file path but no resolvable test name."""

    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/foo/test_bar.py` passes.
- [x] Deliberate-break: break `src/pkg/module.py`, revert, verify named test fails.
"""
    assert parse_deliberate_break_spec(markdown) is None


def test_named_test_line_with_pytest_node_id_is_not_confused_with_force_flag() -> None:
    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/store/test_communication_render_profile.py::test_duplicate_store_option_rejected_without_overwriting_output` exits with status `2` even with `--force`.
- [x] Deliberate-break and revert: restore default argparse store behavior for --store in `src/deliverable_render/cli/render_html.py`, verify the named test fails, and revert.
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id == (
        "tests/store/test_communication_render_profile.py::"
        "test_duplicate_store_option_rejected_without_overwriting_output"
    )
    assert spec.break_file == "src/deliverable_render/cli/render_html.py"


def test_deliberate_break_helper_collects_without_import_error() -> None:
    """Regression: module imports must succeed during pytest collection (no ImportError).

    Issue #262 / sync PR #260: ``_fallback_named_test_line`` must exist on the consumer
    ``scripts/check_deliberate_break.py`` that this module imports at load time.
    """

    assert hasattr(check_deliberate_break, "_fallback_named_test_line")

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
    assert "test_named_test_line_with_pytest_node_id_is_not_confused_with_force_flag" in combined


@pytest.mark.parametrize(
    "mypy_options",
    [
        ("--config-file", "pyproject.toml"),
        ("--config-file=", "--strict"),
        ("--config-file=", "--warn-return-any"),
    ],
    ids=["consumer-config", "standalone", "warn-return-any"],
)
def test_check_deliberate_break_script_is_mypy_clean(
    mypy_options: tuple[str, ...], tmp_path: Path
) -> None:
    """Sync PR #310 inferred Any for paths returned by _infer_break_file."""

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            *mypy_options,
            "--cache-dir",
            str(tmp_path / "mypy-cache"),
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


def test_infer_break_file_ignore_extras_targets_pa_core_config() -> None:
    """Regression: Workflows#4338 handler must resolve pa_core/config.py from PR prose."""

    markdown = """
#### Acceptance criteria
- [x] Named test: `tests/pa_core/test_config.py::test_extra_fields_ignored` passes.
- [x] Deliberate-break: ignore extras in `pa_core/config.py:42`, confirm named test fails, revert.
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.break_file == "pa_core/config.py"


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


_TAMPER_FILE = "tests/store/test_metric_facts.py"
_NEW_TEST = "test_metric_text_names_basis_currency_and_window"
_BASE_SOURCE = f"""
def test_existing():
    {OLD}
"""
_HEAD_ONE_FOR_ONE = f"""
def test_existing():
    {NEW}


def {_NEW_TEST}():
    assert True
"""
_HEAD_DROPPED_ASSERTION = f"""
def test_existing():
    pass


def {_NEW_TEST}():
    assert True
"""


def _fake_tamper_git(
    base_source: str,
    head_source: str,
    calls: list[list[str]],
    *,
    diff_text: str | None = None,
) -> object:
    if diff_text is None:
        diff_text = f"@@ -3 +3 @@\n-    {OLD}\n+    {NEW}\n"
    expected = {
        ("diff", "--name-status", "base...head", "--", _TAMPER_FILE): f"M\t{_TAMPER_FILE}\n",
        (
            "diff",
            "--no-ext-diff",
            "--unified=0",
            "base...head",
            "--",
            _TAMPER_FILE,
        ): diff_text,
        ("merge-base", "base", "head"): "base-sha\n",
        ("show", f"base-sha:{_TAMPER_FILE}"): base_source,
        ("show", f"head:{_TAMPER_FILE}"): head_source,
    }

    def fake_git(args: list[str], cwd: Path, **_kwargs: object) -> SimpleNamespace:
        calls.append(args)
        key = tuple(args)
        if key not in expected:
            raise AssertionError(f"unexpected git call: {args}")
        return SimpleNamespace(stdout=expected[key])

    return fake_git


def test_tamper_check_skips_when_deliberate_break_test_function_is_new(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break, "_git", _fake_tamper_git(_BASE_SOURCE, _HEAD_ONE_FOR_ONE, calls)
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == []
    assert ["show", f"base-sha:{_TAMPER_FILE}"] in calls
    assert ["show", f"head:{_TAMPER_FILE}"] in calls


def test_tamper_check_reports_removal_when_deliberate_test_already_exists(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []
    base_with_test = _BASE_SOURCE + f"\n\ndef {_NEW_TEST}():\n    assert True\n"
    monkeypatch.setattr(
        check_deliberate_break, "_git", _fake_tamper_git(base_with_test, _HEAD_ONE_FOR_ONE, calls)
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {OLD}"]


def test_tamper_check_reports_assertion_dropped_from_existing_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(_BASE_SOURCE, _HEAD_DROPPED_ASSERTION, calls),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {OLD}"]


def test_tamper_check_reports_module_level_assertion_removed_with_new_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for #286: blanket new-test exemption must not clear module-level removals.

    Merged PR #247 returned ``[]`` from ``_changed_assertions`` whenever the deliberate-break
    test was new and existing tests kept assertion counts, which hid module-level removals.
    This test fails on that script revision and passes with lineno-aware exemptions.

    Verified locally:
    ``git show df6ca5c:scripts/check_deliberate_break.py > scripts/check_deliberate_break.py``
    then ``python -m pytest`` this case (expect failure); restore HEAD and re-run (expect pass).
    """

    base = f"{OLD}\n\ndef test_existing():\n    assert True\n"
    head = f"def test_existing():\n    assert True\n\n\ndef {_NEW_TEST}():\n    assert True\n"
    module_diff = f"@@ -1 +0,0 @@\n-{OLD}\n"
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=module_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-{OLD}"]


def test_tamper_check_reports_assertion_relocated_to_new_deliberate_break_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for #294: moving an assertion into the new deliberate-break test must not exempt.

    Verified locally (2026-12-31): in ``_can_exempt``, replace the relocation guard with
    ``return True`` then ``python -m pytest`` this file ``-k relocated`` (expect 3 failures);
    restore HEAD and re-run (expect pass).
    """

    head = f"def test_existing():\n    assert True\n\n\ndef {_NEW_TEST}():\n    {OLD}\n"
    relocate_diff = (
        f"@@ -2,2 +2,3 @@\n"
        f" def test_existing():\n"
        f"-    {OLD}\n"
        f"+    assert True\n"
        f"@@ -4,0 +6,3 @@\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {OLD}\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(_BASE_SOURCE, head, calls, diff_text=relocate_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {OLD}"]


def test_tamper_check_reports_assertion_relocated_with_dummy_replacement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for #294: dummy same-function assertions must not exempt relocation.

    Uses the same deliberate-break procedure as
    ``test_tamper_check_reports_assertion_relocated_to_new_deliberate_break_test``.
    """

    dummy = "assert 1 == 1"
    head = f"def test_existing():\n    {dummy}\n\n\ndef {_NEW_TEST}():\n    {OLD}\n"
    relocate_diff = (
        f"@@ -2,2 +2,3 @@\n"
        f" def test_existing():\n"
        f"-    {OLD}\n"
        f"+    {dummy}\n"
        f"@@ -4,0 +6,3 @@\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {OLD}\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(_BASE_SOURCE, head, calls, diff_text=relocate_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {OLD}"]


def test_tamper_check_exempts_genuine_same_function_replacement_when_old_line_copied_to_new_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Genuine same-function replacement is exempted even when the old line appears in the new test."""

    old_line = "assert response.status_code == 200"
    new_line = "assert response.status_code == 404"
    base = f"def test_existing():\n    {old_line}\n"
    head = f"def test_existing():\n    {new_line}\n\n\ndef {_NEW_TEST}():\n    {old_line}\n"
    diff_text = (
        f"@@ -2 +2,5 @@\n"
        f"-    {old_line}\n"
        f"+    {new_line}\n"
        f"+\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {old_line}\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=diff_text),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == []

    # Syntactic self-comparison and nested-def replacements are still rejected.
    self_cmp = "assert response.status_code == response.status_code"
    head_self_cmp = (
        f"def test_existing():\n    {self_cmp}\n\n\ndef {_NEW_TEST}():\n    {old_line}\n"
    )
    diff_self_cmp = (
        f"@@ -2 +2,5 @@\n"
        f"-    {old_line}\n"
        f"+    {self_cmp}\n"
        f"+\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {old_line}\n"
    )
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head_self_cmp, [], diff_text=diff_self_cmp),
    )
    assert check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    ) == [f"-    {old_line}"]

    head_nested_repl = (
        f"def test_existing():\n"
        f"    def helper():\n"
        f"        {new_line}\n"
        f"    assert True\n\n\n"
        f"def {_NEW_TEST}():\n"
        f"    {old_line}\n"
    )
    diff_nested_repl = (
        f"@@ -2 +2,7 @@\n"
        f"-    {old_line}\n"
        f"+    def helper():\n"
        f"+        {new_line}\n"
        f"+    assert True\n"
        f"+\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {old_line}\n"
    )
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head_nested_repl, [], diff_text=diff_nested_repl),
    )
    assert check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    ) == [f"-    {old_line}"]


def test_tamper_check_exempts_comment_only_edit_when_old_line_copied_to_new_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Comment-only edit keeping the same assertion AST in the source test is not a relocation."""

    old_line = "assert result == expected  # legacy"
    trimmed_line = "assert result == expected"
    base = f"def test_existing():\n    {old_line}\n"
    head = f"def test_existing():\n    {trimmed_line}\n\n\ndef {_NEW_TEST}():\n    {old_line}\n"
    diff_text = (
        f"@@ -2 +2,5 @@\n"
        f"-    {old_line}\n"
        f"+    {trimmed_line}\n"
        f"+\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {old_line}\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=diff_text),
    )
    assert (
        check_deliberate_break._changed_assertions(
            "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
        )
        == []
    )


def test_tamper_check_reports_relocation_above_source_test_without_removed_diff_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Relocation above the source test is caught via AST even when Git emits no `-` line."""

    copied = "assert result == expected  # legacy"
    kept = "assert result != 2"
    base = f"def test_source():\n    {copied}\n    {kept}\n"
    head = (
        f"def {_NEW_TEST}():\n    {copied}\n\n\ndef test_source():\n    assert True\n    {kept}\n"
    )
    # Git LCS diff aligns the copied assertion line, emitting no `-` assertion lines at all.
    aligned_diff = (
        f"@@ -0,0 +1 @@\n"
        f"+def {_NEW_TEST}():\n"
        f"@@ -2,0 +3,4 @@\n"
        f"+\n"
        f"+\n"
        f"+def test_source():\n"
        f"+    assert True\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=aligned_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {copied}"]


def test_tamper_check_reports_long_assertion_relocated_to_new_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for #294: relocation matching must use the full, untruncated line."""

    long_old = f'assert render() == "{"x" * 300}"'
    base = f"def test_existing():\n    {long_old}\n"
    head = f"def test_existing():\n    assert True\n\n\ndef {_NEW_TEST}():\n    {long_old}\n"
    relocate_diff = (
        f"@@ -2 +2,5 @@\n"
        f"-    {long_old}\n"
        f"+    assert True\n"
        f"+\n"
        f"+\n"
        f"+def {_NEW_TEST}():\n"
        f"+    {long_old}\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=relocate_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {long_old}"[:240]]


def test_tamper_check_does_not_treat_nested_if_helper_as_deliberate_test_relocation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Nested defs under if/with are outside the deliberate test's direct body."""

    head_only_nested = (
        f"\ndef test_existing():\n"
        f"    assert True\n\n\n"
        f"def {_NEW_TEST}():\n"
        f"    if True:\n"
        f"        def helper():\n"
        f"            {OLD}\n"
        f"        assert True\n"
    )
    diff_only_nested = (
        f"@@ -3 +3 @@\n"
        f"-    {OLD}\n"
        f"+    assert True\n"
        f"@@ -4,0 +6,5 @@\n"
        f"+def {_NEW_TEST}():\n"
        f"+    if True:\n"
        f"+        def helper():\n"
        f"+            {OLD}\n"
        f"+        assert True\n"
    )
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(_BASE_SOURCE, head_only_nested, calls, diff_text=diff_only_nested),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == []

    # Direct-body assertion inside the same `if` block (outside the nested def) still matches.
    head_with_direct = (
        f"\ndef test_existing():\n"
        f"    assert True\n\n\n"
        f"def {_NEW_TEST}():\n"
        f"    if True:\n"
        f"        def helper():\n"
        f"            assert True\n"
        f"        {OLD}\n"
    )
    diff_with_direct = (
        f"@@ -3 +3 @@\n"
        f"-    {OLD}\n"
        f"+    assert True\n"
        f"@@ -4,0 +6,5 @@\n"
        f"+def {_NEW_TEST}():\n"
        f"+    if True:\n"
        f"+        def helper():\n"
        f"+            assert True\n"
        f"+        {OLD}\n"
    )
    calls_direct: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(_BASE_SOURCE, head_with_direct, calls_direct, diff_text=diff_with_direct),
    )
    removed_direct = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed_direct == [f"-    {OLD}"]

    # Async nested def inside a `with` statement is also excluded from direct-body matching.
    with_async_source = (
        f"def {_NEW_TEST}():\n"
        f"    with context():\n"
        f"        async def helper():\n"
        f"            {OLD}\n"
        f"        assert True\n"
    )
    assert not check_deliberate_break._function_direct_body_contains(
        with_async_source, _NEW_TEST, OLD
    )


def _real_git_tamper(tmp_path: Path, base_source: str, head_source: str) -> list[str]:
    """Commit both sources to a scratch repo and run the tamper check on the real diff."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    test_file = tmp_path / _TAMPER_FILE
    test_file.parent.mkdir(parents=True)
    git("init", "-q")
    commits = []
    for source in (base_source, head_source):
        test_file.write_text(source, encoding="utf-8")
        git("add", _TAMPER_FILE)
        git("commit", "-q", "--no-gpg-sign", "-m", "state")
        commits.append(git("rev-parse", "HEAD"))
    return check_deliberate_break._changed_assertions(
        commits[0], commits[1], _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )


_RAN = "assert compute() == expected"
_REPLACEMENT = "assert compute() == updated"


@pytest.mark.parametrize("new_test_first", [False, True], ids=["below", "above"])
@pytest.mark.parametrize(
    "dead_replacement",
    [
        f"if False:\n        {_REPLACEMENT}",
        f"if not True:\n        {_REPLACEMENT}",
        f"if 1 == 2:\n        {_REPLACEMENT}",
        f"if ready and False:\n        {_REPLACEMENT}",
        f"if True:\n        pass\n    else:\n        {_REPLACEMENT}",
        f"while 0:\n        {_REPLACEMENT}",
        f"for _ in ():\n        {_REPLACEMENT}",
        f"for _ in range(0):\n        {_REPLACEMENT}",
        f"return\n    {_REPLACEMENT}",
        f"pytest.skip('later')\n    {_REPLACEMENT}",
        f"if ready:\n        return\n    else:\n        return\n    {_REPLACEMENT}",
        f"try:\n        return\n    finally:\n        pass\n    {_REPLACEMENT}",
    ],
)
def test_tamper_check_reports_relocation_behind_unreachable_replacement(
    tmp_path: Path, dead_replacement: str, new_test_first: bool
) -> None:
    """Regression for #322: a replacement that never runs must not exempt a relocation."""

    base = f"def test_existing():\n    {_RAN}\n"
    source_test = f"def test_existing():\n    {dead_replacement}\n"
    new_test = f"def {_NEW_TEST}():\n    {_RAN}\n"
    functions = [new_test, source_test] if new_test_first else [source_test, new_test]
    assert _real_git_tamper(tmp_path, base, "\n\n".join(functions)) == [f"-    {_RAN}"]


@pytest.mark.parametrize(
    "live_replacement",
    [
        f"if ready:\n        {_REPLACEMENT}",
        f"if True:\n        {_REPLACEMENT}",
        f"for _ in range(2):\n        {_REPLACEMENT}",
        f"if ready:\n        return\n    {_REPLACEMENT}",
        f"with pytest.raises(ValueError):\n        raise ValueError\n    {_REPLACEMENT}",
        f"try:\n        return load()\n    except OSError:\n        pass\n    {_REPLACEMENT}",
        f"while True:\n        if ready:\n            break\n    {_REPLACEMENT}",
    ],
)
def test_tamper_check_exempts_replacement_that_can_run(
    tmp_path: Path, live_replacement: str
) -> None:
    """Control for #322: runtime-dependent and swallowed exits leave the replacement live."""

    base = f"def test_existing():\n    {_RAN}\n"
    head = f"def test_existing():\n    {live_replacement}\n\n\ndef {_NEW_TEST}():\n    {_RAN}\n"
    assert _real_git_tamper(tmp_path, base, head) == []


def test_tamper_check_reports_relocation_into_dead_code(tmp_path: Path) -> None:
    """Moving a check into an unreachable branch of the new test is still a relocation."""

    base = f"def test_existing():\n    {_RAN}\n"
    head = (
        f"def {_NEW_TEST}():\n    if True:\n        pass\n    else:\n        {_RAN}\n\n\n"
        f"def test_existing():\n    assert True\n"
    )
    assert _real_git_tamper(tmp_path, base, head) == [f"-    {_RAN}"]


@pytest.mark.parametrize(
    ("setup", "check"),
    [
        ("{name} = compute()", "assert {name} == 3"),
        ("{name}, other = compute()", "assert {name} == other"),
        ("import json as {name}", "assert {name}.loads('1') == 1"),
        ("{name} = compute()", "assert all({name} > x for x in range(3))"),
    ],
)
def test_tamper_check_reports_relocation_with_renamed_local(
    tmp_path: Path, setup: str, check: str
) -> None:
    """Regression for #322: renaming a local must not hide a relocated assertion."""

    def body(name: str) -> str:
        return f"    {setup.format(name=name)}\n    {check.format(name=name)}\n"

    base = f"def test_existing():\n{body('result')}"
    head = (
        f"def test_existing():\n    {setup.format(name='result')}\n    assert True\n\n\n"
        f"def {_NEW_TEST}():\n{body('value')}"
    )
    assert _real_git_tamper(tmp_path, base, head) == [f"-    {check.format(name='result')}"]


def test_tamper_check_exempts_local_renamed_within_source_test(tmp_path: Path) -> None:
    """Control for #322: a source test that only renames its own local has lost nothing.

    The second check is dropped, so the source test has a net loss, but the new test holds only
    the renamed check, which the source test still runs.
    """

    base = (
        "def test_existing():\n    result = compute()\n    assert result == 3\n"
        "    assert ready() == state\n"
    )
    head = (
        "def test_existing():\n    value = compute()\n    assert value == 3\n    assert True\n"
        f"\n\ndef {_NEW_TEST}():\n    other = compute()\n    assert other == 3\n"
    )
    assert _real_git_tamper(tmp_path, base, head) == []


def test_tamper_check_does_not_match_different_globals_or_renamed_tests(tmp_path: Path) -> None:
    """Control for #322: only local names are interchangeable, and a test rename is no relocation."""

    base = "def test_existing():\n    assert LEFT == 3\n"
    head = (
        "def test_existing():\n    assert True\n\n\n" f"def {_NEW_TEST}():\n    assert RIGHT == 3\n"
    )
    assert _real_git_tamper(tmp_path / "globals", base, head) == []

    check = "    result = compute()\n    assert result == 3\n"
    renamed_head = (
        f"def test_renamed():\n{check}\n\n"
        f"def {_NEW_TEST}():\n    other = load()\n    assert other == 3\n"
    )
    assert (
        _real_git_tamper(tmp_path / "rename", f"def test_existing():\n{check}", renamed_head) == []
    )


def test_tamper_check_reports_nested_def_assertion_removed_with_new_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Regression for #286: lineno-aware exempts must not clear nested-def removals."""

    nested_old = f"        {OLD}"
    base = f"def test_existing():\n    def inner():\n{nested_old}\n    inner()\n"
    head = f"def test_existing():\n    def inner():\n        pass\n    inner()\n\n\ndef {_NEW_TEST}():\n    assert True\n"
    nested_diff = f"@@ -3 +3 @@\n-{nested_old}\n+        pass\n"
    calls: list[list[str]] = []
    monkeypatch.setattr(
        check_deliberate_break,
        "_git",
        _fake_tamper_git(base, head, calls, diff_text=nested_diff),
    )
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-{nested_old}"]


@pytest.mark.parametrize(
    ("base_check", "head_check"),
    [
        ("    with pytest.raises(ValueError):\n        int('x')", "    int('1')"),
        ("    with raises(ValueError):\n        int('x')", "    int('1')"),
    ],
)
def test_tamper_check_reports_dropped_raises_from_existing_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, base_check: str, head_check: str
) -> None:
    calls: list[list[str]] = []
    base = f"def test_existing():\n{base_check}\n"
    head = f"def test_existing():\n{head_check}\n\n\ndef {_NEW_TEST}():\n    assert True\n"
    monkeypatch.setattr(check_deliberate_break, "_git", _fake_tamper_git(base, head, calls))
    removed = check_deliberate_break._changed_assertions(
        "base", "head", _TAMPER_FILE, tmp_path, deliberate_test_name=_NEW_TEST
    )
    assert removed == [f"-    {OLD}"]
    assert check_deliberate_break._test_function_checks(base) == {"test_existing": 1}


def test_verify_spec_strips_parameter_text_with_double_colon(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, object] = {}

    def fake_changed(*_args: object, deliberate_test_name: str | None = None, **_kw: object):
        seen["name"] = deliberate_test_name
        return ["-    assert x"]

    test_file = tmp_path / "tests" / "test_metric.py"
    test_file.parent.mkdir()
    test_file.write_text("def test_metric():\n    assert True\n", encoding="utf-8")
    monkeypatch.setattr(check_deliberate_break, "_changed_assertions", fake_changed)
    test_id = "tests/test_metric.py::test_metric[net::USD]"
    spec = check_deliberate_break.DeliberateBreakSpec(
        test_id, "tests/test_metric.py", "src/x.py", ("pytest", test_id)
    )
    result = check_deliberate_break.verify_spec(spec, base="base", head="head", cwd=tmp_path)
    assert seen["name"] == "test_metric"
    assert result["verdict"] == check_deliberate_break.VERDICT_BROKEN


def test_function_added_requires_exact_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []
    head = _BASE_SOURCE + "\n\ndef test_existing_extra():\n    assert True\n"
    monkeypatch.setattr(check_deliberate_break, "_git", _fake_tamper_git(_BASE_SOURCE, head, calls))
    assert not check_deliberate_break._test_function_added(
        "base", "head", _TAMPER_FILE, "test_existing", tmp_path
    )
    assert check_deliberate_break._test_function_added(
        "base", "head", _TAMPER_FILE, "test_existing_extra[net]", tmp_path
    )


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


def test_workflows_consumer_helper_exec_loader_matches_module() -> None:
    """Regression for Workflows _load_consumer_deliberate_break_helpers (agents/cursor-253 step 2)."""

    import re

    script_path = Path(__file__).resolve().parents[1] / "scripts" / "check_deliberate_break.py"
    consumer_source = script_path.read_text(encoding="utf-8")
    namespace: dict[str, object] = {"re": re}
    extract_start = consumer_source.index("_PYTEST_NODE_IN_BACKTICKS_RE = re.compile")
    extract_end = consumer_source.index("\ndef _fallback_marker", extract_start)
    exec(consumer_source[extract_start:extract_end], namespace, namespace)
    extract = namespace["_extract_fallback_test_name"]
    samples = (
        "Named test: `tests/test_app.py` with test_widget.",
        "Named test: `tests/test_app.py::test_widget`.",
        "Named test: run `tests/test_app.py` with test_widget-extra.",
    )
    for sample in samples:
        assert extract(sample) == check_deliberate_break._extract_fallback_test_name(sample)


def test_parse_pytest_node_id_in_backticks_extracts_file_and_function() -> None:
    line = (
        "Named test: "
        "`tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window`."
    )
    assert _parse_pytest_node_id_in_backticks(line) == (
        "tests/store/test_metric_facts.py",
        "test_metric_text_names_basis_currency_and_window",
    )


def test_fallback_named_test_line_prefers_confirm_named_test() -> None:
    section = """\
- Named test: `tests/store/test_join_trend_metrics_real_documents.py::test_real_document_metrics_link_every_return_page` passes.
- Named test: a new `tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window`.
"""
    break_line = (
        "Deliberate-break → revert: drop `return_basis` from the text. "
        "Confirm `test_metric_text_names_basis_currency_and_window` fails, then revert."
    )
    picked = _fallback_named_test_line(section, break_line)
    assert "test_metric_text_names_basis_currency_and_window" in picked
    assert "test_real_document_metrics_link_every_return_page" not in picked


@pytest.mark.parametrize(
    ("additional_task", "expected_break_file"),
    [
        (
            "Task: `src/deliverable_render/store/metric_facts.py:139-140` reads fields.",
            "src/deliverable_render/store/metric_facts.py",
        ),
        (
            "Task: ` src/deliverable_render/store/metric_facts.py:139-140 ` reads fields.",
            "src/deliverable_render/store/metric_facts.py",
        ),
        (
            "Task: `src/deliverable_render/store/metric_facts.py:` reads fields.",
            "src/deliverable_render/store/metric_facts.py",
        ),
        ("", "src/deliverable_render/store/communication.py"),
        (
            "Task: `src/../metric_facts.py:139-140` is outside the source tree.",
            "src/deliverable_render/store/communication.py",
        ),
        (
            "Task: `src/invalid path/metric_facts.py:139-140` is a prose label.",
            "src/deliverable_render/store/communication.py",
        ),
        (
            "Task: `src/deliverable_render/store/metric_facts.py: line 139` is a prose location.",
            "src/deliverable_render/store/communication.py",
        ),
        (
            "Task: `src/deliverable_render/store/metric_facts.yaml:139` configures the fields.",
            "src/deliverable_render/store/communication.py",
        ),
    ],
    ids=[
        "prefer-metric-facts",
        "padded-source-path",
        "source-path-ending-in-colon",
        "first-source-path",
        "parent-path",
        "prose-label",
        "prose-location",
        "non-python-source",
    ],
)
def test_fallback_marker_links_deliberate_break_to_confirm_named_test(
    additional_task: str, expected_break_file: str
) -> None:
    markdown = f"""\
## Acceptance Criteria
- Named test: `tests/store/test_join_trend_metrics_real_documents.py::test_real_document_metrics_link_every_return_page` passes.
- Named test: a new `tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window`.
- Deliberate-break → revert: drop `return_basis` from the text. Confirm `test_metric_text_names_basis_currency_and_window` fails, then revert.

Task: `src/deliverable_render/store/communication.py:120` prepares the output.
{additional_task}
"""
    section = markdown.split("## Acceptance Criteria", 1)[1]
    spec = _fallback_marker(section, markdown)
    assert spec is not None
    assert spec.test_id == (
        "tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window"
    )
    assert spec.break_file == expected_break_file


def test_parse_deliberate_break_spec_uses_deliberate_break_confirm_test_name() -> None:
    body = """\
## Acceptance criteria
- [ ] Named test: `tests/store/test_join_trend_metrics_real_documents.py::test_real_document_metrics_link_every_return_page` passes.
- [ ] Named test: a new `tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window`.
- [ ] Deliberate-break → revert: drop `return_basis` from the text. Confirm `test_metric_text_names_basis_currency_and_window` fails, then revert.

`src/deliverable_render/store/metric_facts.py:224-235`: build the text.
"""
    spec = parse_deliberate_break_spec(body)
    assert spec is not None
    assert spec.test_id == (
        "tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window"
    )
    assert spec.break_file == "src/deliverable_render/store/metric_facts.py"


@pytest.mark.parametrize(
    "source_reference",
    [
        pytest.param("The change is scoped to the helper.", id="no-src-reference"),
        pytest.param("An example uses `/workspace/metric_facts.py:42`.", id="absolute-path"),
        pytest.param("A prose label refers to `src/metric facts.py:42`.", id="prose-label"),
        pytest.param(
            "A prose location refers to `src/metric_facts.py: line 42`.", id="prose-location"
        ),
        pytest.param("An example uses `src/../metric_facts.py:42`.", id="parent-path"),
        pytest.param(r"An example uses `src/pkg\..\metric_facts.py:42`.", id="backslash-parent"),
    ],
)
def test_text_mutation_falls_back_to_script_outside_src(source_reference: str) -> None:
    body = f"""\
## Tasks
- {source_reference}
- Update `scripts/check_deliberate_break.py`.

## Acceptance Criteria
- Named test: `tests/test_helper.py::test_selected_source`.
- Deliberate-break → revert: drop `selected_source` from the text.
  Confirm `test_selected_source` fails, then revert.
"""
    spec = parse_deliberate_break_spec(body)

    assert spec is not None
    assert spec.test_id == "tests/test_helper.py::test_selected_source"
    assert spec.break_file == "scripts/check_deliberate_break.py"


@pytest.mark.parametrize(
    ("additional_reference", "later_source"),
    [
        pytest.param("", "", id="padded-source-only"),
        pytest.param(
            "- See `src/metric_facts.py: line 42` for background.", "", id="skip-prose-location"
        ),
        pytest.param("", "- Also update `src/summary.py`.", id="first-source-wins"),
    ],
)
def test_text_mutation_prefers_valid_python_path_over_yaml_fallback(
    additional_reference: str, later_source: str
) -> None:
    body = f"""\
## Tasks
- Configure the fields in `config/fields.yaml`.
{additional_reference}
- Build the text in ` src/communication.py:42-44 `.
{later_source}

## Acceptance Criteria
- Named test: `tests/test_helper.py::test_selected_source`.
- Deliberate-break: drop `selected_source` from the text and confirm `test_selected_source` fails.
"""
    spec = parse_deliberate_break_spec(body)

    assert spec is not None
    assert spec.break_file == "src/communication.py"


@pytest.mark.parametrize(
    "ignored_reference",
    [
        pytest.param("/workspace/metric_facts.py:42", id="absolute-path"),
        pytest.param(r"\\server\share\metric_facts.py:42", id="network-path"),
        pytest.param("../metric_facts.py:42", id="parent-path"),
        pytest.param(r"src/subdir\..\metric_facts.py:42", id="backslash-parent"),
    ],
)
def test_text_mutation_prefers_repo_relative_revert_target(ignored_reference: str) -> None:
    body = f"""\
## Tasks
- Build the text in `src/metric_facts.py`.

## Acceptance Criteria
- Named test: `tests/test_helper.py::test_selected_source`.
- Deliberate-break: drop `selected_source` from the text, revert `{ignored_reference}`, then revert `scripts/check_deliberate_break.py:24` and confirm `test_selected_source` fails.
"""
    spec = parse_deliberate_break_spec(body)

    assert spec is not None
    assert spec.break_file == "scripts/check_deliberate_break.py"


def test_fallback_named_test_line_skips_passing_control_listed_first() -> None:
    section = """\
- Named test: `tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window`.
- Named test: `tests/store/test_join_trend_metrics_real_documents.py::test_real_document_metrics_link_every_return_page` passes.
"""
    break_line = (
        "Deliberate-break: drop `return_basis` from the text. Confirm "
        "`test_real_document_metrics_link_every_return_page` still passes and "
        "`test_metric_text_names_basis_currency_and_window` fails."
    )
    picked = _fallback_named_test_line(section, break_line)
    assert "test_metric_text_names_basis_currency_and_window" in picked
    assert "test_real_document_metrics_link_every_return_page" not in picked


def test_ambiguous_failing_tests_still_produce_a_spec() -> None:
    section = """\
- Named test: `tests/a_test.py::test_alpha`.
- Named test: `tests/b_test.py::test_beta`.
"""
    break_line = "Deliberate-break: break `src/pkg/mod.py`; confirm `test_alpha` fails and `test_beta` fails."
    assert _fallback_named_test_line(section, break_line).endswith("`tests/a_test.py::test_alpha`.")
    spec = parse_deliberate_break_spec(
        "## Acceptance criteria\n" + section + "- " + break_line + "\n"
    )
    assert spec is not None
    assert spec.test_id == "tests/a_test.py::test_alpha"


def test_fallback_named_test_line_matches_exact_identifier() -> None:
    section = """\
- Named test: `tests/a_test.py::test_alpha_extra`.
- Named test: `tests/a_test.py::test_alpha`.
"""
    break_line = "Deliberate-break: confirm `test_alpha` fails."
    assert _fallback_named_test_line(section, break_line).endswith("`tests/a_test.py::test_alpha`.")


def test_acceptance_criteria_ignores_conflicting_prose_after_auto_status_summary_end() -> None:
    markdown = """\
## Acceptance criteria
- [x] Named test: `tests/foo/test_bar.py::test_before_cutoff` passes.
- [x] Deliberate-break: break `src/pkg/module.py`, revert, confirm named test fails.
<!-- auto-status-summary:end -->
- [x] Named test: `tests/other/test_wrong.py::test_after_cutoff` passes.
- [x] Deliberate-break: break `src/other/wrong.py`, revert.
"""
    section = _acceptance_criteria(markdown)
    assert "test_after_cutoff" not in section
    assert "wrong.py" not in section
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id == "tests/foo/test_bar.py::test_before_cutoff"
    assert spec.break_file == "src/pkg/module.py"


def test_parse_deliberate_break_spec_returns_explicit_marker_after_auto_status_summary_end() -> (
    None
):
    markdown = """\
## Acceptance criteria
- [x] Named test: `tests/foo/test_bar.py::test_ignored` passes.
<!-- auto-status-summary:end -->
<!-- deliberate-break: test=tests/foo/test_bar.py::test_from_marker test-file=tests/foo/test_bar.py break-file=src/pkg/module.py -->
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id == "tests/foo/test_bar.py::test_from_marker"
    assert spec.test_file == "tests/foo/test_bar.py"
    assert spec.break_file == "src/pkg/module.py"


def test_extract_fallback_test_name_returns_bracketed_name_with_file_elsewhere_on_line() -> None:
    named_line = (
        "Named test: `test_case[value]` in `tests/foo/test_bar.py` passes after deliberate-break."
    )
    assert _extract_fallback_test_name(named_line) == "test_case[value]"
    markdown = f"""\
## Acceptance criteria
- [x] {named_line}
- [x] Deliberate-break: break `src/pkg/module.py`, revert, confirm named test fails.
"""
    spec = parse_deliberate_break_spec(markdown)
    assert spec is not None
    assert spec.test_id == "tests/foo/test_bar.py::test_case[value]"
    assert spec.test_file == "tests/foo/test_bar.py"


def test_parse_deliberate_break_spec_keeps_parameterized_node_id() -> None:
    body = """\
## Acceptance criteria
- [ ] Named test: `tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window[net]`.
- [ ] Deliberate-break → revert: drop `return_basis` from the text. Confirm `test_metric_text_names_basis_currency_and_window` fails, then revert.

`src/deliverable_render/store/metric_facts.py:224-235`: build the text.
"""
    spec = parse_deliberate_break_spec(body)
    assert spec is not None
    assert spec.test_file == "tests/store/test_metric_facts.py"
    assert spec.test_id == (
        "tests/store/test_metric_facts.py::test_metric_text_names_basis_currency_and_window[net]"
    )
