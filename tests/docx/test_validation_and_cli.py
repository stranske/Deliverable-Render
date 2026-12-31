"""Validation and CLI tests for docx memo renderer."""

import errno
import json
import os
from pathlib import Path

import pytest

from deliverable_render.cli import _output
from deliverable_render.cli.render_docx import main
from deliverable_render.docx.memo import (
    MemoValidationError,
    render_change_memo,
    render_continuity_memo,
)
from deliverable_render.store import StoreValidationError, StructuredStore

FIXTURE = Path("tests/fixtures/stores/consultant_change_minimal.json")


def _identity_alias_path(path: Path, alternate_name: str) -> Path:
    """Path that shares inode with ``path`` (case alias or hard link)."""
    alias = path.parent / alternate_name
    if path.exists() and alias.exists():
        try:
            if os.path.samefile(path, alias):
                return alias
        except FileNotFoundError:
            pass
    if alias.exists():
        alias.unlink()
    os.link(path, alias)
    return alias


def test_validation_malformed_row_fields() -> None:
    data = json.loads(FIXTURE.read_text())
    data["changes"][0]["tier"] = 123  # Not a string
    with pytest.raises(MemoValidationError, match="tier must be a string"):
        StructuredStore.from_dict(data)


def test_validation_rejects_unknown_tier_before_render() -> None:
    data = json.loads(FIXTURE.read_text())
    data["changes"][0]["tier"] = "T9"

    with pytest.raises(StoreValidationError, match=r"tier must be one of T1, T2, T3; got 'T9'"):
        StructuredStore.from_dict(data)


def test_validation_missing_or_non_array_changes() -> None:
    data = json.loads(FIXTURE.read_text())
    del data["changes"]
    with pytest.raises(MemoValidationError, match="changes must be an array"):
        StructuredStore.from_dict(data)

    data["changes"] = "not an array"
    with pytest.raises(MemoValidationError, match="changes must be an array"):
        StructuredStore.from_dict(data)


def test_validation_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{bad json")
    with pytest.raises(json.JSONDecodeError):
        StructuredStore.from_json(path)


def test_renderer_no_material_changes(tmp_path: Path) -> None:
    data = json.loads(FIXTURE.read_text())
    for change in data["changes"]:
        change["tier"] = "T3"
    store = StructuredStore.from_dict(data)
    with pytest.raises(MemoValidationError, match="No material T1/T2 changes to render"):
        render_change_memo(store, tmp_path / "out.docx")


def test_renderer_no_continuity_rows(tmp_path: Path) -> None:
    data = json.loads(FIXTURE.read_text())
    data["continuity"] = []
    store = StructuredStore.from_dict(data)
    with pytest.raises(MemoValidationError, match="No continuity rows to render"):
        render_continuity_memo(store, tmp_path / "out.docx")


def test_cli_change_memo(tmp_path: Path) -> None:
    out = tmp_path / "change.docx"
    assert main(["--store", str(FIXTURE), "--out", str(out), "--kind", "change"]) == 0
    assert out.exists()


def test_cli_continuity_memo(tmp_path: Path) -> None:
    out = tmp_path / "continuity.docx"
    assert main(["--store", str(FIXTURE), "--out", str(out), "--kind", "continuity"]) == 0
    assert out.exists()


def test_cli_rejects_unknown_tier_without_writing_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(FIXTURE.read_text())
    data["changes"][0]["tier"] = "T9"
    store = tmp_path / "invalid-tier.json"
    store.write_text(json.dumps(data))
    out = tmp_path / "change.docx"

    assert main(["--store", str(store), "--out", str(out), "--kind", "change"]) == 2
    assert not out.exists()
    assert "tier must be one of T1, T2, T3; got 'T9'" in capsys.readouterr().err


def test_cli_preserves_existing_output_unless_forced(tmp_path: Path) -> None:
    out = tmp_path / "change.docx"
    out.write_bytes(b"existing")
    args = ["--store", str(FIXTURE), "--out", str(out)]

    assert main(args) == 2
    assert out.read_bytes() == b"existing"

    assert main([*args, "--force"]) == 0
    assert out.read_bytes().startswith(b"PK")


def test_cli_cannot_replace_its_input_store(tmp_path: Path) -> None:
    store = tmp_path / "store.json"
    original = FIXTURE.read_bytes()
    store.write_bytes(original)

    assert main(["--store", str(store), "--out", str(store), "--force"]) == 2
    assert store.read_bytes() == original


def test_cli_cannot_replace_its_input_store_identity_alias(tmp_path: Path) -> None:
    store = tmp_path / "store.json"
    original = FIXTURE.read_bytes()
    store.write_bytes(original)
    alias = _identity_alias_path(store, "STORE.json")

    assert main(["--store", str(store), "--out", str(alias), "--force"]) == 2
    assert store.read_bytes() == original


def test_cli_force_replaces_distinct_existing_output(tmp_path: Path) -> None:
    store = tmp_path / "store.json"
    store.write_bytes(FIXTURE.read_bytes())
    out = tmp_path / "memo.docx"
    out.write_bytes(b"replace-me")

    assert main(["--store", str(store), "--out", str(out), "--force"]) == 0
    assert out.read_bytes().startswith(b"PK")
    assert not os.path.samefile(store, out)


def _filesystem_is_case_insensitive(directory: Path) -> bool:
    probe = directory / "case_probe_a"
    probe.write_text("a", encoding="utf-8")
    try:
        return (directory / "CASE_PROBE_A").exists()
    finally:
        probe.unlink(missing_ok=True)
        (directory / "CASE_PROBE_A").unlink(missing_ok=True)


def test_cli_case_only_distinct_paths_remain_usable(tmp_path: Path) -> None:
    if _filesystem_is_case_insensitive(tmp_path):
        # Two distinct files that differ only by case cannot exist here; identity-alias
        # coverage applies instead. Case-sensitive CI runs the branch below (A3).
        store = tmp_path / "store.json"
        out = tmp_path / "distinct-memo.docx"
        store.write_bytes(FIXTURE.read_bytes())
        out.write_bytes(b"replace-me")
        assert main(["--store", str(store), "--out", str(out), "--force"]) == 0
        assert store.read_bytes() == FIXTURE.read_bytes()
        assert out.read_bytes().startswith(b"PK")
        assert not os.path.samefile(store, out)
        return
    store_lower = tmp_path / "store.json"
    store_upper = tmp_path / "STORE.JSON"
    store_lower.write_bytes(FIXTURE.read_bytes())
    store_upper.write_bytes(b"distinct-planned-output")

    assert main(["--store", str(store_lower), "--out", str(store_upper), "--force"]) == 0
    assert store_lower.read_bytes() == FIXTURE.read_bytes()
    assert store_upper.read_bytes().startswith(b"PK")


@pytest.mark.parametrize(
    ("error_code", "expect_guidance"),
    [(errno.ENOTSUP, True), (errno.EOPNOTSUPP, True), (errno.EACCES, False)],
)
def test_cli_output_link_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error_code: int,
    expect_guidance: bool,
) -> None:
    output = tmp_path / "memo.docx"

    def reject_link(source: str, destination: Path) -> None:
        assert Path(source).read_bytes().startswith(b"PK")
        assert destination == output
        raise OSError(error_code, "filesystem diagnostic")

    monkeypatch.setattr(_output.os, "link", reject_link)
    assert main(["--store", str(FIXTURE), "--out", str(output)]) == 2

    diagnostic = capsys.readouterr().err
    assert "filesystem diagnostic" in diagnostic
    assert ("compatible local folder" in diagnostic) is expect_guidance
    if expect_guidance:
        assert str(output) in diagnostic
        assert "hard links" in diagnostic
    assert not output.exists()
    assert not list(tmp_path.iterdir())
