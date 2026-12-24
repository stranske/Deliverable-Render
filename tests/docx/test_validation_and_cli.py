"""Validation and CLI tests for docx memo renderer."""

import errno
import json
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
