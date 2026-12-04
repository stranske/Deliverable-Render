"""Offline tests for scripts/refresh_upstream_fixtures.py."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "refresh_upstream_fixtures.py"
COMMITTED_UPSTREAM = REPO_ROOT / "tests" / "fixtures" / "upstream"
COMMITTED_OUTPUT = COMMITTED_UPSTREAM / "mosaic-output"


def _load_refresh_module():
    spec = importlib.util.spec_from_file_location("refresh_upstream_fixtures", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load {SCRIPT_PATH}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(name="refresh_ctx")
def refresh_ctx_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_refresh_module()
    upstream = tmp_path / "upstream"
    shutil.copytree(COMMITTED_UPSTREAM, upstream)
    pins_path = upstream / "PINS.json"
    output_dir = upstream / "mosaic-output"
    monkeypatch.setattr(mod, "PINS_PATH", pins_path)
    monkeypatch.setattr(mod, "OUTPUT_DIR", output_dir)
    return mod, pins_path, output_dir


def _pins_snapshot(pins_path: Path) -> str:
    return pins_path.read_text(encoding="utf-8")


def test_commit_override_not_persisted_when_refresh_fails(refresh_ctx) -> None:
    mod, pins_path, _output_dir = refresh_ctx
    before = _pins_snapshot(pins_path)

    def fail_producer(pin, tmp_root: Path) -> Path:
        raise mod.StepError(["git", "clone"], "network disabled in test")

    with patch.object(mod, "_refresh_producer", side_effect=fail_producer):
        exit_code = mod.main(["--commit", "importer=0000000000000000000000000000000000000000"])

    assert exit_code == 1
    assert _pins_snapshot(pins_path) == before


def test_commit_override_persisted_after_unchanged_refresh(
    refresh_ctx, capsys: pytest.CaptureFixture[str]
) -> None:
    mod, pins_path, output_dir = refresh_ctx
    new_importer_commit = "1111111111111111111111111111111111111111"

    def fake_producer(pin, tmp_root: Path) -> Path:
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(output_dir, out_dir)
        return out_dir

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
    ):
        exit_code = mod.main(["--commit", f"importer={new_importer_commit}"])

    assert exit_code == 0
    assert "unchanged mosaic-output" in capsys.readouterr().out
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert pins["importer"]["commit"] == new_importer_commit


def test_incomplete_committed_fixture_is_not_treated_as_unchanged(
    refresh_ctx, capsys: pytest.CaptureFixture[str]
) -> None:
    mod, pins_path, output_dir = refresh_ctx
    (output_dir / "document-paths.json").unlink()

    def fake_producer(pin, tmp_root: Path) -> Path:
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(COMMITTED_OUTPUT, out_dir)
        return out_dir

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
        patch.object(mod, "_replace_output_dir", wraps=mod._replace_output_dir) as replace_mock,
    ):
        exit_code = mod.main([])

    assert exit_code == 0
    assert replace_mock.called
    assert "updated mosaic-output" in capsys.readouterr().out
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert pins["store_sha256"] == mod._sha256_file(output_dir / "render-store.json")


def test_pin_write_failure_restores_committed_output(refresh_ctx) -> None:
    mod, pins_path, output_dir = refresh_ctx
    before_store = (output_dir / "render-store.json").read_bytes()

    def fake_producer(pin, tmp_root: Path) -> Path:
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(COMMITTED_OUTPUT, out_dir)
        store_path = out_dir / "render-store.json"
        store_path.write_bytes(store_path.read_bytes() + b" ")
        return out_dir

    def failing_write_pins(pins_path_arg: Path, data: dict) -> None:
        raise OSError("simulated pin write failure")

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
        patch.object(mod, "_write_pins", side_effect=failing_write_pins),
        pytest.raises(OSError, match="simulated pin write failure"),
    ):
        mod.main([])

    assert (output_dir / "render-store.json").read_bytes() == before_store
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert pins == json.loads(COMMITTED_UPSTREAM.joinpath("PINS.json").read_text(encoding="utf-8"))


def test_pin_write_failure_removes_output_when_target_was_absent(refresh_ctx) -> None:
    mod, pins_path, output_dir = refresh_ctx
    shutil.rmtree(output_dir)

    def fake_producer(pin, tmp_root: Path) -> Path:
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(COMMITTED_OUTPUT, out_dir)
        store_path = out_dir / "render-store.json"
        store_path.write_bytes(store_path.read_bytes() + b" ")
        return out_dir

    def failing_write_pins(pins_path_arg: Path, data: dict) -> None:
        raise OSError("simulated pin write failure")

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
        patch.object(mod, "_write_pins", side_effect=failing_write_pins),
        pytest.raises(OSError, match="simulated pin write failure"),
    ):
        mod.main([])

    assert not output_dir.exists()
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert pins == json.loads(COMMITTED_UPSTREAM.joinpath("PINS.json").read_text(encoding="utf-8"))


REAL_SET_NAME = "mosaic-output-real-documents"


def _producer(pin_set: dict, name: str) -> dict:
    return next(pin for pin in pin_set["producers"] if pin["name"] == name)


def test_commit_override_moves_both_pin_sets(
    refresh_ctx, capsys: pytest.CaptureFixture[str]
) -> None:
    mod, pins_path, output_dir = refresh_ctx
    new_commit = "2222222222222222222222222222222222222222"
    seen: list[tuple[str, str, str]] = []

    def fake_producer(pin, tmp_root: Path) -> Path:
        seen.append((tmp_root.name, pin["name"], pin["commit"]))
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        committed = (
            output_dir if tmp_root.name == output_dir.name else output_dir.parent / REAL_SET_NAME
        )
        shutil.copytree(committed, out_dir)
        return out_dir

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
    ):
        exit_code = mod.main(["--commit", f"doc-lineage={new_commit}"])

    assert exit_code == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["unchanged mosaic-output", f"unchanged {REAL_SET_NAME}"]
    assert ("mosaic-output", "doc-lineage", new_commit) in seen
    assert (REAL_SET_NAME, "doc-lineage", new_commit) in seen
    pins = json.loads(pins_path.read_text(encoding="utf-8"))
    assert _producer(pins, "doc-lineage")["commit"] == new_commit
    assert _producer(pins["real_documents"], "doc-lineage")["commit"] == new_commit


def test_failure_in_real_document_set_changes_nothing(refresh_ctx) -> None:
    mod, pins_path, output_dir = refresh_ctx
    before_pins = _pins_snapshot(pins_path)
    before_store = (output_dir / "render-store.json").read_bytes()

    def fake_producer(pin, tmp_root: Path) -> Path:
        if tmp_root.name == REAL_SET_NAME:
            raise mod.StepError(["bash", "scripts/emit_real_document_run.sh"], "simulated failure")
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(COMMITTED_OUTPUT, out_dir)
        store_path = out_dir / "render-store.json"
        store_path.write_bytes(store_path.read_bytes() + b" ")
        return out_dir

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
    ):
        exit_code = mod.main([])

    assert exit_code == 1
    assert _pins_snapshot(pins_path) == before_pins
    assert (output_dir / "render-store.json").read_bytes() == before_store


def test_failed_restoration_does_not_stop_rollback(refresh_ctx) -> None:
    mod, pins_path, output_dir = refresh_ctx
    before_pins = _pins_snapshot(pins_path)
    before_store = (output_dir / "render-store.json").read_bytes()
    restore = mod._restore_output_from_backup

    def fake_producer(pin, tmp_root: Path) -> Path:
        run_dir = tmp_root / f"{pin['name']}-run"
        run_dir.mkdir()
        return run_dir

    def fake_importer(importer, *, run_dirs, tmp_root: Path) -> Path:
        out_dir = tmp_root / "mosaic-output"
        shutil.copytree(COMMITTED_OUTPUT, out_dir)
        store_path = out_dir / "render-store.json"
        store_path.write_bytes(store_path.read_bytes() + b" ")
        return out_dir

    def failing_write_pins(pins_path_arg: Path, data: dict) -> None:
        raise OSError("simulated pin write failure")

    def restore_except_real_set(backup_dir: Path, target_dir: Path) -> None:
        if target_dir.name == REAL_SET_NAME:
            raise OSError("simulated restore failure")
        restore(backup_dir, target_dir)

    with (
        patch.object(mod, "_refresh_producer", side_effect=fake_producer),
        patch.object(mod, "_refresh_importer", side_effect=fake_importer),
        patch.object(mod, "_write_pins", side_effect=failing_write_pins),
        patch.object(mod, "_restore_output_from_backup", side_effect=restore_except_real_set),
        pytest.raises(OSError, match="simulated pin write failure") as raised,
    ):
        mod.main([])

    # The reference folder is restored although the real-document restore failed first.
    assert (output_dir / "render-store.json").read_bytes() == before_store
    assert _pins_snapshot(pins_path) == before_pins
    notes = getattr(raised.value, "__notes__", [])
    assert len(notes) == 1
    assert REAL_SET_NAME in notes[0]
    assert "previous contents are kept at" in notes[0]
    kept_at = Path(notes[0].rsplit("kept at ", 1)[1])
    assert (kept_at / "render-store.json").is_file()
