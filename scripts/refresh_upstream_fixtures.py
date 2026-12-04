#!/usr/bin/env python3
"""Refresh committed Manager-Mosaic output from pinned producer and importer commits.

Refreshes the reference-run set (top level of PINS.json) into mosaic-output/ and, when
present, the ``real_documents`` set into mosaic-output-real-documents/.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
UPSTREAM_DIR = REPO_ROOT / "tests" / "fixtures" / "upstream"
PINS_PATH = UPSTREAM_DIR / "PINS.json"
OUTPUT_DIR = UPSTREAM_DIR / "mosaic-output"
REQUIRED_FILES: tuple[str, ...] = (
    "mosaic-records.jsonl",
    "render-store.json",
    "document-paths.json",
)
GIT_REPO_ENV_VARS: tuple[str, ...] = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
)

PIN_NAMES = frozenset({"importer", "doc-lineage", "inv-man-intake"})
REAL_DOCUMENTS_KEY = "real_documents"
REAL_DOCUMENTS_OUTPUT_NAME = "mosaic-output-real-documents"


class StepError(RuntimeError):
    """Raised when a refresh step fails."""

    def __init__(self, command: Sequence[str], output: str) -> None:
        super().__init__(output)
        self.command = list(command)
        self.output = output


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run_step(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> None:
    try:
        completed = subprocess.run(
            list(command),
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise StepError(command, str(exc)) from exc

    if completed.returncode != 0:
        parts = [part for part in (completed.stdout.strip(), completed.stderr.strip()) if part]
        combined = "\n".join(parts) if parts else f"exited with status {completed.returncode}"
        raise StepError(command, combined)


def _venv_bin_dir(venv_dir: Path) -> Path:
    bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    if bin_dir.is_dir():
        return bin_dir
    return venv_dir / "bin"


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    for var in GIT_REPO_ENV_VARS:
        env.pop(var, None)
    return env


def _venv_env(venv_dir: Path, venv_bin: Path) -> dict[str, str]:
    env = _git_env()
    existing_path = env.get("PATH", "")
    env["PATH"] = f"{venv_bin}{os.pathsep}{existing_path}" if existing_path else str(venv_bin)
    env["VIRTUAL_ENV"] = str(venv_dir)
    env.pop("PYTHONHOME", None)
    return env


def _write_pins(pins_path: Path, data: dict[str, Any]) -> None:
    serialized = json.dumps(data, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".PINS.tmp-", dir=pins_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
        os.replace(tmp_path, pins_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _file_tree_sha256(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    hashes: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            rel = path.relative_to(root).as_posix()
            hashes[rel] = _sha256_file(path)
    return hashes


def _output_matches_committed(generated: Path, committed: Path) -> bool:
    for filename in REQUIRED_FILES:
        generated_file = generated / filename
        committed_file = committed / filename
        if not committed_file.is_file() or not generated_file.is_file():
            return False
        if _sha256_file(generated_file) != _sha256_file(committed_file):
            return False
    if not (committed / "source").is_dir() or not (generated / "source").is_dir():
        return False
    return _file_tree_sha256(generated / "source") == _file_tree_sha256(committed / "source")


def _replace_output_dir(out_dir: Path, target_dir: Path) -> Path | None:
    staging_dir = Path(tempfile.mkdtemp(prefix=".mosaic-output.tmp-", dir=target_dir.parent))
    backup_dir: Path | None = None
    try:
        for filename in REQUIRED_FILES:
            shutil.copy2(out_dir / filename, staging_dir / filename)
        shutil.copytree(out_dir / "source", staging_dir / "source")

        if target_dir.exists():
            backup_dir = Path(tempfile.mkdtemp(prefix=".mosaic-output.bak-", dir=target_dir.parent))
            backup_dir.rmdir()
            target_dir.rename(backup_dir)

        staging_dir.rename(target_dir)
    except BaseException:
        if backup_dir is not None and backup_dir.exists() and not target_dir.exists():
            backup_dir.rename(target_dir)
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    return backup_dir


def _discard_backup_dir(backup_dir: Path | None) -> None:
    if backup_dir is not None and backup_dir.exists():
        shutil.rmtree(backup_dir)


def _restore_output_from_backup(backup_dir: Path, target_dir: Path) -> None:
    if target_dir.exists():
        shutil.rmtree(target_dir)
    backup_dir.rename(target_dir)


def _producer_pin(pins_data: dict[str, Any], name: str) -> dict[str, Any]:
    for pin in pins_data.get("producers", []):
        if pin.get("name") == name:
            return pin
    raise KeyError(name)


def _apply_commit_overrides(pins_data: dict[str, Any], overrides: dict[str, str]) -> bool:
    changed = False
    if not overrides:
        return changed
    if "importer" in overrides:
        pins_data["importer"]["commit"] = overrides["importer"]
        changed = True
    for pin_name, commit in overrides.items():
        if pin_name == "importer":
            continue
        _producer_pin(pins_data, pin_name)["commit"] = commit
        changed = True
    return changed


def _pin_sets(pins_data: dict[str, Any]) -> list[tuple[str, dict[str, Any], Path]]:
    """Return (label, pin set, committed output folder) for each pinned set.

    The top level of PINS.json is the reference-run set. An optional
    ``real_documents`` object with the same shape pins the producers' real-document
    runs. Both sets use the same pin names, so one ``--commit NAME=SHA`` moves both.
    The real-document folder is derived from OUTPUT_DIR at call time.
    """
    sets: list[tuple[str, dict[str, Any], Path]] = [(OUTPUT_DIR.name, pins_data, OUTPUT_DIR)]
    real_documents = pins_data.get(REAL_DOCUMENTS_KEY)
    if real_documents is not None:
        sets.append(
            (
                REAL_DOCUMENTS_OUTPUT_NAME,
                real_documents,
                OUTPUT_DIR.parent / REAL_DOCUMENTS_OUTPUT_NAME,
            )
        )
    return sets


def _expand_command(
    command_template: Sequence[str],
    *,
    run_dirs: dict[str, Path],
    output_dir: Path,
) -> list[str]:
    expanded: list[str] = []
    for part in command_template:
        text = part
        text = text.replace("{output}", str(output_dir))
        for name, run_dir in run_dirs.items():
            text = text.replace(f"{{run:{name}}}", str(run_dir))
        expanded.append(text)
    return expanded


def _refresh_producer(pin: dict[str, Any], tmp_root: Path) -> Path:
    name = str(pin["name"])
    repo = str(pin["repo"])
    commit = str(pin["commit"])
    extras = [str(item) for item in pin.get("extras", [])]
    command_template = [str(part) for part in pin["command"]]

    clone_dir = tmp_root / f"{name}-repo"
    venv_dir = tmp_root / f"{name}-venv"
    out_dir = tmp_root / f"{name}-run"
    out_dir.mkdir()

    repo_url = f"https://github.com/{repo}.git"
    git_env = _git_env()
    _run_step(["git", "clone", repo_url, str(clone_dir)], env=git_env)
    _run_step(["git", "checkout", commit], cwd=clone_dir, env=git_env)
    _run_step([sys.executable, "-m", "venv", str(venv_dir)])

    venv_bin = _venv_bin_dir(venv_dir)
    venv_python = venv_bin / ("python.exe" if os.name == "nt" else "python")
    env = _venv_env(venv_dir, venv_bin)

    install_spec = f".[{','.join(extras)}]" if extras else "."
    _run_step(
        [str(venv_python), "-m", "pip", "install", "-e", install_spec],
        cwd=clone_dir,
        env=env,
    )

    emit_command = _expand_command(command_template, run_dirs={}, output_dir=out_dir)
    _run_step(emit_command, cwd=clone_dir, env=env)
    return out_dir


def _refresh_importer(
    importer: dict[str, Any],
    *,
    run_dirs: dict[str, Path],
    tmp_root: Path,
) -> Path:
    repo = str(importer["repo"])
    commit = str(importer["commit"])
    command_template = [str(part) for part in importer["command"]]

    clone_dir = tmp_root / "importer-repo"
    venv_dir = tmp_root / "importer-venv"
    out_dir = tmp_root / "mosaic-output"
    out_dir.mkdir()

    repo_url = f"https://github.com/{repo}.git"
    git_env = _git_env()
    _run_step(["git", "clone", repo_url, str(clone_dir)], env=git_env)
    _run_step(["git", "checkout", commit], cwd=clone_dir, env=git_env)
    _run_step([sys.executable, "-m", "venv", str(venv_dir)])

    venv_bin = _venv_bin_dir(venv_dir)
    venv_python = venv_bin / ("python.exe" if os.name == "nt" else "python")
    env = _venv_env(venv_dir, venv_bin)
    _run_step(
        [str(venv_python), "-m", "pip", "install", "-e", "."],
        cwd=clone_dir,
        env=env,
    )

    import_command = _expand_command(
        command_template,
        run_dirs=run_dirs,
        output_dir=out_dir,
    )
    _run_step(import_command, cwd=clone_dir, env=env)

    missing: list[str] = [
        filename for filename in REQUIRED_FILES if not (out_dir / filename).is_file()
    ]
    if not (out_dir / "source").is_dir():
        missing.append("source/")
    if missing:
        raise StepError(
            import_command,
            f"expected output missing from {out_dir}: {', '.join(missing)}",
        )
    return out_dir


def _parse_commit_override(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError(f"expected <name>=<sha>, got {value!r}")
    name, commit = value.split("=", 1)
    if name not in PIN_NAMES:
        raise argparse.ArgumentTypeError(
            f"unknown pin name {name!r} (known: {', '.join(sorted(PIN_NAMES))})"
        )
    commit = commit.strip()
    if not commit:
        raise argparse.ArgumentTypeError(f"missing commit SHA in {value!r}")
    return name, commit


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Regenerate tests/fixtures/upstream/mosaic-output (and "
            "mosaic-output-real-documents, when PINS.json has real_documents) from PINS.json."
        )
    )
    parser.add_argument(
        "--commit",
        action="append",
        type=_parse_commit_override,
        metavar="NAME=SHA",
        help="Move importer, doc-lineage, or inv-man-intake to another commit (repeatable).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        pins_data: dict[str, Any] = json.loads(PINS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"error: unable to read {PINS_PATH}: {exc}", file=sys.stderr)
        return 1

    overrides = dict(args.commit or [])
    pin_sets = _pin_sets(pins_data)
    pins_mutated = False
    for _label, set_data, _target_dir in pin_sets:
        if _apply_commit_overrides(set_data, overrides):
            pins_mutated = True

    try:
        with tempfile.TemporaryDirectory(prefix="deliverable-render-upstream-") as tmp_root_str:
            tmp_root = Path(tmp_root_str)
            # Run every set before touching the committed tree, so a failed step in
            # either set leaves both output folders and PINS.json as they were.
            generated: list[tuple[str, dict[str, Any], Path, Path]] = []
            for label, set_data, target_dir in pin_sets:
                set_root = tmp_root / label
                set_root.mkdir()
                run_dirs: dict[str, Path] = {}
                for pin in set_data.get("producers", []):
                    run_dirs[str(pin["name"])] = _refresh_producer(pin, set_root)
                out_dir = _refresh_importer(
                    set_data["importer"],
                    run_dirs=run_dirs,
                    tmp_root=set_root,
                )
                generated.append((label, set_data, target_dir, out_dir))

            messages: list[str] = []
            replaced: list[tuple[Path, Path | None]] = []
            try:
                for label, set_data, target_dir, out_dir in generated:
                    old_hash = str(set_data.get("store_sha256", ""))
                    new_hash = _sha256_file(out_dir / "render-store.json")
                    if new_hash == old_hash and _output_matches_committed(out_dir, target_dir):
                        messages.append(f"unchanged {label}")
                        continue
                    backup_dir = _replace_output_dir(out_dir, target_dir)
                    replaced.append((target_dir, backup_dir))
                    set_data["store_sha256"] = new_hash
                    messages.append(f"updated {label} {old_hash} -> {new_hash}")
                if replaced or pins_mutated:
                    _write_pins(PINS_PATH, pins_data)
            except BaseException as exc:
                # Attempt every restoration even if one fails, keep the backup of any
                # folder that could not be restored, and re-raise the initiating error.
                for target_dir, backup_dir in reversed(replaced):
                    try:
                        if backup_dir is not None:
                            _restore_output_from_backup(backup_dir, target_dir)
                        elif target_dir.exists():
                            shutil.rmtree(target_dir)
                    except Exception as restore_exc:  # noqa: BLE001 - keep rolling back
                        kept = (
                            f"; its previous contents are kept at {backup_dir}"
                            if backup_dir is not None and backup_dir.exists()
                            else ""
                        )
                        exc.add_note(f"rollback of {target_dir} failed: {restore_exc!r}{kept}")
                raise
            for _target_dir, backup_dir in replaced:
                _discard_backup_dir(backup_dir)
            for message in messages:
                print(message)
            return 0
    except StepError as exc:
        print(f"failed command: {shlex.join(exc.command)}", file=sys.stderr)
        if exc.output:
            print(exc.output, file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
