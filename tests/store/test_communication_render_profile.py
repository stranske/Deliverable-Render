"""End-to-end synthesis profile: one validated store, three public commands."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from pptx import Presentation

from deliverable_render.cli.render_docx import main as docx_main
from deliverable_render.cli.render_html import main as html_main
from deliverable_render.cli.render_pptx import main as pptx_main
from deliverable_render.pptx.manifest import DeckBuildError, DeckManifest, build_deck
from deliverable_render.store.communication import (
    CommunicationRenderError,
    _extract_monetary_figures,
    adapt_memo,
    adapt_profile,
    adapt_store,
    load_profile,
)
from deliverable_render.store.validate import main as validate_main
from deliverable_render.store.validate import project_evidence, validate_store
from docx import Document

HERE = Path(__file__).parent.parent
FIXTURES = HERE / "fixtures" / "stores"
STORE = FIXTURES / "communication_render.json"
PATHS = FIXTURES / "communication_paths.json"
MEMO = FIXTURES / "communication_memo.json"
MANIFEST = FIXTURES / "communication_deck.json"
TEMPLATE = HERE / "fixtures" / "deck" / "synthetic_template.pptx"
CAPITAL_MENTION = "entry-1/mention/f3359b9b00ee729d"


def _identity_alias_path(path: Path, alternate_name: str) -> Path:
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


@pytest.mark.parametrize("existing_output", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_populated_template_cli_preserves_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    existing_output: bool,
    force: bool,
) -> None:
    presentation = Presentation(TEMPLATE)
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "STALE TEMPLATE SLIDE"
    template = tmp_path / "populated.pptx"
    presentation.save(template)
    original_template = template.read_bytes()
    output = tmp_path / "deck.pptx"
    original_output = b"previous reviewed deck bytes"
    if existing_output:
        output.write_bytes(original_output)

    args = [
        "--store",
        str(STORE),
        "--document-paths",
        str(PATHS),
        "--manifest",
        str(MANIFEST),
        "--template",
        str(template),
        "--out",
        str(output),
    ]
    if force:
        args.append("--force")
    assert pptx_main(args) == 2
    error = capsys.readouterr().err
    assert "render-pptx-deck:" in error
    assert "template contains 1 existing slide" in error
    if existing_output:
        assert output.read_bytes() == original_output
    else:
        assert not output.exists()
    assert template.read_bytes() == original_template


def _diagnostic_args(output: Path, manifest: Path = MANIFEST) -> list[str]:
    return [
        "--store",
        str(STORE),
        "--document-paths",
        str(PATHS),
        "--manifest",
        str(manifest),
        "--template",
        str(TEMPLATE),
        "--out",
        str(output),
    ]


def test_pptx_cli_summary_and_uncovered_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "partial.pptx"
    assert pptx_main(_diagnostic_args(output)) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "slides_built": 1,
        "slides_carried": 0,
        "slides_dropped_with_reason": 0,
        "slides_missing_source": 0,
    }
    assert captured.err == (
        "render-pptx-deck: warning: uncovered_record_ids (2): "
        '["entry-1/thesis", "entry-1/publication"]; allow_empty blank slides: 0\n'
    )
    assert len(Presentation(output).slides) == 1


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_pptx_cli_strict_uncovered_preserves_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], existing: bool, force: bool
) -> None:
    output = tmp_path / "strict.pptx"
    if existing:
        output.write_bytes(b"preserve existing output")
    args = _diagnostic_args(output) + ["--strict"] + (["--force"] if force else [])
    assert pptx_main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "uncovered_record_ids (2)" in captured.err
    assert "strict mode requires every store record" in captured.err
    assert output.read_bytes() == b"preserve existing output" if existing else not output.exists()


def test_pptx_cli_blank_warning_and_nonzero_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "manifest.json"
    slides = [
        {
            "slide_id": str(i),
            "title": "Content",
            "layout": "Title and Content",
            "source": "record:" + record.record_id,
        }
        for i, record in enumerate(adapt_profile(STORE, PATHS).records)
    ]
    slides += [
        {
            "slide_id": "blank",
            "title": "Blank",
            "layout": "Title and Content",
            "source": "record:missing",
            "allow_empty": True,
        },
        {"slide_id": "dropped", "dropped_reason": "retired"},
    ]
    manifest.write_text(json.dumps({"slides": slides}))
    output = tmp_path / "complete.pptx"
    assert (
        pptx_main(
            _diagnostic_args(output, manifest) + ["--strict", "--prior-manifest", str(manifest)]
        )
        == 0
    )
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {
        "slides_built": 4,
        "slides_carried": 4,
        "slides_dropped_with_reason": 1,
        "slides_missing_source": 1,
    }
    assert captured.err == (
        "render-pptx-deck: warning: uncovered_record_ids (0): []; allow_empty blank slides: 1\n"
    )
    assert len(Presentation(output).slides) == 4


def test_pptx_cli_strict_complete_has_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": str(i),
                        "title": "Content",
                        "layout": "Title and Content",
                        "source": "record:" + record.record_id,
                    }
                    for i, record in enumerate(adapt_profile(STORE, PATHS).records)
                ]
            }
        )
    )
    assert pptx_main(_diagnostic_args(tmp_path / "complete.pptx", manifest) + ["--strict"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out)["slides_built"] == 3
    assert captured.err == ""


def _html_hub_args(store: Path, paths: Path, output: Path, *extra: str) -> list[str]:
    return [
        "--store",
        str(store),
        "--document-paths",
        str(paths),
        "--out",
        str(output),
        *extra,
    ]


def test_html_hub_warns_once_for_repeated_missing_citation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mapping = tmp_path / "paths.json"
    missing_path = tmp_path / "offline-source.pdf"
    mapping.write_text(json.dumps({"doc-1": str(missing_path)}), encoding="utf-8")
    output = tmp_path / "hub.html"

    assert html_main(_html_hub_args(STORE, mapping, output)) == 0
    assert output.is_file()
    err = capsys.readouterr().err
    assert "missing cited source file(s) (1)" in err
    assert err.count('"doc-1"') == 1


def test_html_hub_maps_every_document_path_for_alias_protection(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cited = tmp_path / "cited.pdf"
    cited.write_bytes(b"cited source bytes")
    uncited = tmp_path / "uncited-only.pdf"
    uncited.write_bytes(b"unused mapping target")
    mapping = tmp_path / "paths.json"
    mapping.write_text(
        json.dumps({"doc-1": str(cited), "unused-map": str(uncited)}),
        encoding="utf-8",
    )
    output = tmp_path / "hub.html"

    assert html_main(_html_hub_args(STORE, mapping, output)) == 0
    capsys.readouterr()

    assert html_main(_html_hub_args(STORE, mapping, uncited, "--force")) == 2
    assert uncited.read_bytes() == b"unused mapping target"
    assert "output path aliases a rendering input" in capsys.readouterr().err


@pytest.mark.parametrize("existing_output", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_html_hub_strict_missing_cited_preserves_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    existing_output: bool,
    force: bool,
) -> None:
    mapping = tmp_path / "paths.json"
    mapping.write_text(
        json.dumps({"doc-1": str(tmp_path / "missing-local.pdf")}),
        encoding="utf-8",
    )
    output = tmp_path / "hub.html"
    preserved = b"reviewed offline hub bytes"
    if existing_output:
        output.write_bytes(preserved)
    extras = ["--strict"] + (["--force"] if force else [])

    assert html_main(_html_hub_args(STORE, mapping, output, *extras)) == 2
    err = capsys.readouterr().err
    assert "strict mode rejects missing cited source files" in err
    assert output.read_bytes() == preserved if existing_output else not output.exists()


def test_html_hub_strict_passes_when_only_uncited_source_missing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"].append({"name": "doc-2", "date": "2025-03-01"})
    store_path = tmp_path / "store.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    cited_path = tmp_path / "cited.pdf"
    cited_path.write_bytes(b"cited")
    mapping = tmp_path / "paths.json"
    mapping.write_text(
        json.dumps({"doc-1": str(cited_path), "doc-2": str(tmp_path / "absent.pdf")}),
        encoding="utf-8",
    )
    output = tmp_path / "hub.html"

    assert html_main(_html_hub_args(store_path, mapping, output, "--strict")) == 0
    err = capsys.readouterr().err
    assert "missing cited source" not in err
    assert output.is_file()


def test_html_hub_strict_still_fails_when_required_mapping_key_absent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mapping = tmp_path / "paths.json"
    mapping.write_text("{}", encoding="utf-8")
    output = tmp_path / "hub.html"

    assert html_main(_html_hub_args(STORE, mapping, output, "--strict")) == 2
    assert not output.exists()
    err = capsys.readouterr().err
    assert "document-path mapping missing" in err
    assert "missing cited source" not in err


def test_deliberate_break_strict_missing_cited_must_fail_then_restore(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deliberate-break gate: skipping strict refusal must publish hubs with dead links."""
    import deliverable_render.cli.render_html as render_html_cli

    def noop_refuse(_store, *, strict: bool) -> None:
        return None

    mapping = tmp_path / "paths.json"
    mapping.write_text(
        json.dumps({"doc-1": str(tmp_path / "missing-local.pdf")}),
        encoding="utf-8",
    )
    hub_out = tmp_path / "hub.html"
    hub_argv = _html_hub_args(STORE, mapping, hub_out, "--strict")

    monkeypatch.setattr(render_html_cli, "refuse_strict_missing_cited_sources", noop_refuse)
    assert html_main(hub_argv) == 0
    assert hub_out.is_file()
    capsys.readouterr()

    monkeypatch.undo()
    hub_out.unlink(missing_ok=True)
    assert html_main(hub_argv) == 2
    err = capsys.readouterr().err
    assert "strict mode rejects missing cited source files" in err
    assert not hub_out.exists()


def test_pptx_cli_publish_failure_has_no_success_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "existing.pptx"
    output.write_bytes(b"existing")
    assert pptx_main(_diagnostic_args(output)) == 2
    assert capsys.readouterr().out == ""
    assert output.read_bytes() == b"existing"


def test_validated_store_renders_all_three_public_outputs(tmp_path: Path) -> None:
    assert validate_store(STORE).valid
    data, paths = load_profile(STORE, PATHS)
    adapted = adapt_store(data, paths)
    assert [record.record_id for record in adapted.records] == [
        CAPITAL_MENTION,
        "entry-1/thesis",
        "entry-1/publication",
    ]
    assert adapted.records[0].evidence[0].page == 3
    assert adapted.records[1].text == "Assets of $36B"
    assert adapted.records[2].text == "Quarterly letter published"
    assert adapted.records[2].evidence[0].page == 4

    html = tmp_path / "hub.html"
    pptx = tmp_path / "deck.pptx"
    docx = tmp_path / "memo.docx"
    assert (
        html_main(["--store", str(STORE), "--document-paths", str(PATHS), "--out", str(html)]) == 0
    )
    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(TEMPLATE),
                "--out",
                str(pptx),
            ]
        )
        == 0
    )
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(MEMO),
                "--out",
                str(docx),
            ]
        )
        == 0
    )
    assert all(path.stat().st_size > 100 for path in (html, pptx, docx))
    page = html.read_text(encoding="utf-8")
    assert "file:///synthetic/source%20document.pdf#page=3" in page
    assert "https://" not in page and "http://" not in page
    assert "Capital of $36B" in page
    assert "Quarterly letter published" in page
    assert "file:///synthetic/source%20document.pdf#page=4" in page
    assert Presentation(pptx).slides[0].shapes.title.text == "Capital"
    assert "Assets of $36B" in " ".join(p.text for p in Document(docx).paragraphs)


def test_posix_literal_backslash_document_path_renders_in_html_hub(tmp_path: Path) -> None:
    paths = tmp_path / "paths.json"
    paths.write_text(json.dumps({"doc-1": "/synthetic/a\\b.pdf"}), encoding="utf-8")
    html = tmp_path / "hub.html"
    assert (
        html_main(["--store", str(STORE), "--document-paths", str(paths), "--out", str(html)]) == 0
    )
    page = html.read_text(encoding="utf-8")
    assert "file:///synthetic/a%5Cb.pdf#page=3" in page
    assert "file:///synthetic/a%5Cb.pdf#page=4" in page


def _resolve_console_script(command: str) -> Path:
    """Resolve an installed console script from the active Python environment."""
    # Resolve the parent directory rather than sys.executable itself: in standard
    # venvs, bin/python is a symlink to the base interpreter outside the venv.
    return Path(sys.executable).parent.resolve() / command


def test_installed_console_commands_render_all_three_outputs(tmp_path: Path) -> None:
    outputs = {
        "render-html-hub": tmp_path / "console-hub.html",
        "render-pptx-deck": tmp_path / "console-deck.pptx",
        "render-docx-memo": tmp_path / "console-memo.docx",
    }
    arguments = {
        "render-html-hub": [
            "--store",
            str(STORE),
            "--document-paths",
            str(PATHS),
        ],
        "render-pptx-deck": [
            "--store",
            str(STORE),
            "--document-paths",
            str(PATHS),
            "--manifest",
            str(MANIFEST),
            "--template",
            str(TEMPLATE),
        ],
        "render-docx-memo": [
            "--profile",
            "communication-synthesis",
            "--store",
            str(STORE),
            "--document-paths",
            str(PATHS),
            "--memo-overlay",
            str(MEMO),
        ],
    }

    for command, output in outputs.items():
        executable = _resolve_console_script(command)
        assert executable.is_file(), f"console script is not installed: {command}"
        result = subprocess.run(
            [str(executable), *arguments[command], "--out", str(output)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert output.stat().st_size > 100

    page = outputs["render-html-hub"].read_text(encoding="utf-8")
    assert "https://" not in page and "http://" not in page


def test_console_script_ignores_stale_global_path_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale_bin = tmp_path / "stale-bin"
    stale_bin.mkdir()
    for command in ("render-html-hub", "render-pptx-deck", "render-docx-memo"):
        stale_script = stale_bin / command
        stale_script.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        stale_script.chmod(0o755)

    venv_bin = Path(sys.executable).parent.resolve()
    monkeypatch.setenv("PATH", f"{stale_bin}{os.pathsep}{venv_bin}")
    assert shutil.which("render-html-hub") == str(stale_bin / "render-html-hub")

    output_dir = tmp_path / "outputs"
    output_dir.mkdir()
    test_installed_console_commands_render_all_three_outputs(output_dir)


def test_duplicate_store_option_rejected_without_overwriting_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    second_store = tmp_path / "second-store.json"
    shutil.copyfile(STORE, second_store)
    alternate_paths = tmp_path / "paths-alt.json"
    shutil.copyfile(PATHS, alternate_paths)
    preserved = b"pre-existing reviewed output"

    html_out = tmp_path / "hub.html"
    html_out.write_bytes(preserved)
    html_args = [
        "--store",
        str(STORE),
        "--store",
        str(second_store),
        "--document-paths",
        str(PATHS),
        "--out",
        str(html_out),
        "--force",
    ]
    assert html_main(html_args) == 2
    assert html_out.read_bytes() == preserved
    html_err = capsys.readouterr().err
    assert "--store" in html_err
    assert "cannot be specified more than once" in html_err
    assert not html_err.startswith("render-html-hub:")

    fresh_html_out = tmp_path / "fresh-hub.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--store",
                str(second_store),
                "--document-paths",
                str(PATHS),
                "--out",
                str(fresh_html_out),
            ]
        )
        == 2
    )
    assert not fresh_html_out.exists()

    deck_out = tmp_path / "deck.pptx"
    deck_out.write_bytes(preserved)
    pptx_args = [
        "--store",
        str(STORE),
        "--store",
        str(second_store),
        "--document-paths",
        str(PATHS),
        "--manifest",
        str(MANIFEST),
        "--template",
        str(TEMPLATE),
        "--out",
        str(deck_out),
        "--force",
    ]
    assert pptx_main(pptx_args) == 2
    assert deck_out.read_bytes() == preserved
    pptx_err = capsys.readouterr().err
    assert "--store" in pptx_err
    assert "cannot be specified more than once" in pptx_err

    docx_out = tmp_path / "memo.docx"
    docx_out.write_bytes(preserved)
    docx_args = [
        "--profile",
        "communication-synthesis",
        "--store",
        str(STORE),
        "--store",
        str(second_store),
        "--document-paths",
        str(PATHS),
        "--memo-overlay",
        str(MEMO),
        "--out",
        str(docx_out),
        "--force",
    ]
    assert docx_main(docx_args) == 2
    assert docx_out.read_bytes() == preserved
    docx_err = capsys.readouterr().err
    assert "--store" in docx_err
    assert "cannot be specified more than once" in docx_err

    duplicate_out = tmp_path / "duplicate-out.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--out",
                str(html_out),
                "--out",
                str(duplicate_out),
                "--force",
            ]
        )
        == 2
    )
    assert html_out.read_bytes() == preserved
    assert not duplicate_out.exists()
    out_err = capsys.readouterr().err
    assert "--out" in out_err
    assert "cannot be specified more than once" in out_err

    paths_dup_out = tmp_path / "paths-dup.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--document-paths",
                str(alternate_paths),
                "--out",
                str(paths_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not paths_dup_out.exists()
    paths_err = capsys.readouterr().err
    assert "--document-paths" in paths_err
    assert "cannot be specified more than once" in paths_err

    alternate_manifest = tmp_path / "manifest-alt.json"
    shutil.copyfile(MANIFEST, alternate_manifest)
    manifest_dup_out = tmp_path / "manifest-dup.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--manifest",
                str(alternate_manifest),
                "--template",
                str(TEMPLATE),
                "--out",
                str(manifest_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not manifest_dup_out.exists()
    manifest_err = capsys.readouterr().err
    assert "--manifest" in manifest_err
    assert "cannot be specified more than once" in manifest_err

    alternate_memo = tmp_path / "memo-alt.json"
    shutil.copyfile(MEMO, alternate_memo)
    memo_dup_out = tmp_path / "memo-dup.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(MEMO),
                "--memo-overlay",
                str(alternate_memo),
                "--out",
                str(memo_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not memo_dup_out.exists()
    memo_err = capsys.readouterr().err
    assert "--memo-overlay" in memo_err
    assert "cannot be specified more than once" in memo_err

    alternate_template = tmp_path / "template-alt.pptx"
    shutil.copyfile(TEMPLATE, alternate_template)
    template_dup_out = tmp_path / "template-dup.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(TEMPLATE),
                "--template",
                str(alternate_template),
                "--out",
                str(template_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not template_dup_out.exists()
    template_err = capsys.readouterr().err
    assert "--template" in template_err
    assert "cannot be specified more than once" in template_err

    alternate_prior = tmp_path / "prior-manifest.json"
    shutil.copyfile(MANIFEST, alternate_prior)
    prior_dup_out = tmp_path / "prior-dup.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--prior-manifest",
                str(MANIFEST),
                "--prior-manifest",
                str(alternate_prior),
                "--template",
                str(TEMPLATE),
                "--out",
                str(prior_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not prior_dup_out.exists()
    prior_err = capsys.readouterr().err
    assert "--prior-manifest" in prior_err
    assert "cannot be specified more than once" in prior_err

    kind_dup_out = tmp_path / "kind-dup.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(MEMO),
                "--kind",
                "change",
                "--kind",
                "continuity",
                "--out",
                str(kind_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not kind_dup_out.exists()
    kind_err = capsys.readouterr().err
    assert "--kind" in kind_err
    assert "cannot be specified more than once" in kind_err

    title_dup_out = tmp_path / "title-dup.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--title",
                "First title",
                "--title",
                "Second title",
                "--out",
                str(title_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not title_dup_out.exists()
    title_err = capsys.readouterr().err
    assert "--title" in title_err
    assert "cannot be specified more than once" in title_err

    view_dup_out = tmp_path / "view-dup.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--view",
                "list",
                "--view",
                "grid",
                "--out",
                str(view_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not view_dup_out.exists()
    view_err = capsys.readouterr().err
    assert "--view" in view_err
    assert "cannot be specified more than once" in view_err

    root_a = tmp_path / "root-a"
    root_b = tmp_path / "root-b"
    root_a.mkdir()
    root_b.mkdir()
    root_dup_out = tmp_path / "root-dup.html"
    assert (
        html_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--document-root",
                str(root_a),
                "--document-root",
                str(root_b),
                "--out",
                str(root_dup_out),
                "--force",
            ]
        )
        == 2
    )
    assert not root_dup_out.exists()
    root_err = capsys.readouterr().err
    assert "--document-root" in root_err
    assert "cannot be specified more than once" in root_err


def test_deliberate_break_duplicate_store_must_fail_then_restore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Deliberate-break gate: overwriting --store must allow duplicate stores to render."""
    from deliverable_render.cli._argparse import StoreOnce

    second_store = tmp_path / "second-store.json"
    shutil.copyfile(STORE, second_store)
    broken_out = tmp_path / "broken-hub.html"
    fixed_out = tmp_path / "fixed-hub.html"
    shared_tail = [
        "--store",
        str(STORE),
        "--store",
        str(second_store),
        "--document-paths",
        str(PATHS),
    ]
    broken_args = [*shared_tail, "--out", str(broken_out)]
    fixed_args = [*shared_tail, "--out", str(fixed_out)]

    def overwrite_only(
        self,
        parser,
        namespace,
        values,
        option_string=None,
    ) -> None:
        setattr(namespace, self.dest, values)

    original_call = StoreOnce.__call__
    StoreOnce.__call__ = overwrite_only  # type: ignore[method-assign]
    try:
        assert html_main(broken_args) == 0
        assert broken_out.exists()
    finally:
        StoreOnce.__call__ = original_call  # type: ignore[method-assign]

    capsys.readouterr()
    assert html_main(fixed_args) == 2
    assert not fixed_out.exists()
    err = capsys.readouterr().err
    assert "--store" in err
    assert "cannot be specified more than once" in err


def test_missing_document_path_fails_before_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mapping = tmp_path / "paths.json"
    mapping.write_text("{}", encoding="utf-8")
    commands = (
        (
            html_main,
            ["--store", str(STORE), "--document-paths", str(mapping)],
            tmp_path / "hub.html",
        ),
        (
            pptx_main,
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(mapping),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(TEMPLATE),
            ],
            tmp_path / "deck.pptx",
        ),
        (
            docx_main,
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(mapping),
                "--memo-overlay",
                str(MEMO),
            ],
            tmp_path / "memo.docx",
        ),
    )
    for command, args, out in commands:
        assert command([*args, "--out", str(out)]) == 2
        assert not out.exists()

    errors = capsys.readouterr().err
    assert errors.count("document-path mapping missing") == len(commands)
    data = json.loads(STORE.read_text(encoding="utf-8"))
    with pytest.raises(CommunicationRenderError, match="must be an absolute local path"):
        adapt_store(data, {"doc-1": "relative/source.pdf"})


def test_adapter_requires_mapping_for_uncited_documents(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"].append({"name": "uncited-doc", "date": "2025-02-01"})
    store_path = tmp_path / "store.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    assert validate_store(store_path).valid

    with pytest.raises(
        CommunicationRenderError, match="document-path mapping missing for 'uncited-doc'"
    ):
        adapt_profile(store_path, PATHS)


@pytest.mark.parametrize("pointer_path", [("mentions", 0, "src"), ("pub", "src")])
def test_validator_rejects_evidence_source_not_in_documents(
    tmp_path: Path, pointer_path: tuple[str | int, ...]
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    pointer = data["entries"][0]
    for part in pointer_path:
        pointer = pointer[part]
    pointer["stable_id"] = "ghost-doc"
    store_path = tmp_path / f"orphan-evidence-{pointer_path[0]}.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "orphan-reference"
        and issue.path.endswith("/src/source_id")
        and "'ghost-doc' does not resolve in documents" in issue.message
        for issue in report.issues
    )


@pytest.mark.parametrize("with_invalid_detail", [False, True])
def test_validator_rejects_pub_without_detail_or_state(
    tmp_path: Path, with_invalid_detail: bool
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    publication = data["entries"][0].get("pub")
    assert isinstance(publication, dict)
    publication.pop("detail", None)
    publication.pop("state", None)
    expected_path = "/entries/0/pub"
    if with_invalid_detail:
        publication["detail"] = 42
        expected_path += "/detail"
    store_path = tmp_path / "pub-no-detail.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "missing-pub-detail"
        and issue.path == expected_path
        and "nonempty detail or state" in issue.message
        for issue in report.issues
    )


def test_publication_render_falls_back_from_blank_detail_to_state() -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    publication = data["entries"][0].get("pub")
    assert isinstance(publication, dict)
    publication["detail"] = "   "
    publication["state"] = "Published via state fallback"

    adapted = adapt_store(data, json.loads(PATHS.read_text(encoding="utf-8")))

    publication_record = next(
        record for record in adapted.records if record.record_id == "entry-1/publication"
    )
    assert publication_record.text == "Published via state fallback"


def _unsourced_publication_store(
    tmp_path: Path, *, detail: str | None = None, state: str | None = None
) -> Path:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    entry = data["entries"][0]
    publication: dict[str, object] = {}
    if detail is not None:
        publication["detail"] = detail
    if state is not None:
        publication["state"] = state
    entry["pub"] = publication
    store_path = tmp_path / "unsourced-publication.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    return store_path


def test_unsourced_publication_detail_renders_with_no_evidence_in_html(
    tmp_path: Path,
) -> None:
    store_path = _unsourced_publication_store(
        tmp_path, detail="Fee letter withdrawn", state="WITHDRAWN"
    )
    html_path = tmp_path / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(store_path),
                "--document-paths",
                str(PATHS),
                "--out",
                str(html_path),
            ]
        )
        == 0
    )
    html = html_path.read_text(encoding="utf-8")
    assert "Fee letter withdrawn" in html
    assert "entry-1/publication" in html
    publication_row = next(row for row in html.split("</tr>") if "entry-1/publication" in row)
    assert "No evidence" in publication_row


def test_unsourced_publication_state_renders_with_no_evidence_in_html(
    tmp_path: Path,
) -> None:
    store_path = _unsourced_publication_store(tmp_path, state="WITHDRAWN")
    html_path = tmp_path / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(store_path),
                "--document-paths",
                str(PATHS),
                "--out",
                str(html_path),
            ]
        )
        == 0
    )
    html = html_path.read_text(encoding="utf-8")
    assert "WITHDRAWN" in html
    publication_row = next(row for row in html.split("</tr>") if "entry-1/publication" in row)
    assert "No evidence" in publication_row


def test_unsourced_publication_in_deck_uncovered_warning_and_slide_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_path = _unsourced_publication_store(
        tmp_path, detail="Fee letter withdrawn", state="WITHDRAWN"
    )
    partial_manifest = tmp_path / "capital-only.json"
    partial_manifest.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": "capital",
                        "title": "Capital",
                        "layout": "Title and Content",
                        "source": f"record:{CAPITAL_MENTION}",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    uncovered_output = tmp_path / "partial.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(store_path),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(partial_manifest),
                "--template",
                str(TEMPLATE),
                "--out",
                str(uncovered_output),
            ]
        )
        == 0
    )
    uncovered_err = capsys.readouterr().err
    assert '"entry-1/publication"' in uncovered_err

    pub_manifest = tmp_path / "publication-slide.json"
    pub_manifest.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": "publication",
                        "title": "Publication",
                        "layout": "Title and Content",
                        "source": "record:entry-1/publication",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    pub_output = tmp_path / "publication.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(store_path),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(pub_manifest),
                "--template",
                str(TEMPLATE),
                "--out",
                str(pub_output),
            ]
        )
        == 0
    )
    assert capsys.readouterr().err == (
        "render-pptx-deck: warning: uncovered_record_ids (2): "
        '["entry-1/mention/f3359b9b00ee729d", "entry-1/thesis"]; '
        "allow_empty blank slides: 0\n"
    )
    slide_text = " ".join(
        shape.text for shape in Presentation(pub_output).slides[0].shapes if hasattr(shape, "text")
    )
    assert "Fee letter withdrawn" in slide_text


def test_valid_evidence_fixture_renders_unsourced_publication_state(
    tmp_path: Path,
) -> None:
    store_path = FIXTURES / "valid_evidence_store.json"
    assert validate_store(store_path).valid
    adapted = adapt_profile(store_path, PATHS)
    publication_record = next(
        record for record in adapted.records if record.record_id == "entry-1/publication"
    )
    assert publication_record.text == "COMPLETED"
    assert publication_record.evidence == ()

    html_path = tmp_path / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(store_path),
                "--document-paths",
                str(PATHS),
                "--out",
                str(html_path),
            ]
        )
        == 0
    )
    html = html_path.read_text(encoding="utf-8")
    assert "COMPLETED" in html
    publication_row = next(row for row in html.split("</tr>") if "entry-1/publication" in row)
    assert "No evidence" in publication_row


def test_validator_rejects_duplicate_document_identity(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"].append({"name": "doc-1"})
    store_path = tmp_path / "duplicate-document.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "duplicate-document-identity"
        and issue.path == "/documents/1/name"
        and "duplicate document identity 'doc-1'" in issue.message
        for issue in report.issues
    )


def test_validator_rejects_duplicate_document_stable_id(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"][0]["stable_id"] = "doc-1"
    data["documents"].append({"name": "doc-2", "stable_id": "doc-1"})
    store_path = tmp_path / "duplicate-document-stable-id.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "duplicate-document-identity"
        and issue.path == "/documents/1/stable_id"
        and "duplicate document identity 'doc-1'" in issue.message
        for issue in report.issues
    )


def test_validator_rejects_thesis_or_pub_without_resolvable_period(tmp_path: Path) -> None:
    base = json.loads(STORE.read_text(encoding="utf-8"))
    for entry in base["entries"]:
        entry.pop("first", None)
        entry.pop("last", None)

    thesis_only = deepcopy(base)
    store_path = tmp_path / "thesis-without-period.json"
    store_path.write_text(json.dumps(thesis_only), encoding="utf-8")
    thesis_report = validate_store(store_path)
    assert not thesis_report.valid
    assert any(
        issue.code == "missing-entry-period" and issue.path.endswith("/thesis")
        for issue in thesis_report.issues
    )

    pub_only = deepcopy(base)
    for entry in pub_only["entries"]:
        entry.pop("thesis", None)
    pub_path = tmp_path / "pub-without-period.json"
    pub_path.write_text(json.dumps(pub_only), encoding="utf-8")
    pub_report = validate_store(pub_path)
    assert not pub_report.valid
    assert any(
        issue.code == "missing-entry-period" and issue.path.endswith("/pub")
        for issue in pub_report.issues
    )

    unsourced_pub_only = deepcopy(base)
    for entry in unsourced_pub_only["entries"]:
        entry.pop("thesis", None)
        publication = entry.get("pub")
        assert isinstance(publication, dict)
        publication.pop("src", None)
    unsourced_path = tmp_path / "unsourced-pub-without-period.json"
    unsourced_path.write_text(json.dumps(unsourced_pub_only), encoding="utf-8")
    unsourced_report = validate_store(unsourced_path)
    assert not unsourced_report.valid
    assert any(
        issue.code == "missing-entry-period" and issue.path.endswith("/pub")
        for issue in unsourced_report.issues
    )


def test_validator_rejects_unknown_period_id_without_missing_entry_period_suppressed(
    tmp_path: Path,
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    for entry in data["entries"]:
        entry.pop("last", None)
        entry["first"] = "period-does-not-exist"
    store_path = tmp_path / "thesis-unknown-period.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "missing-entry-period" and issue.path.endswith("/thesis")
        for issue in report.issues
    )


def test_validator_prefers_distinct_stable_ids_over_equal_names(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"][0]["stable_id"] = "doc-1"
    data["documents"].append({"name": "doc-1", "stable_id": "doc-2"})
    store_path = tmp_path / "same-name-distinct-stable-ids.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert report.valid


def test_adapter_does_not_replace_an_explicit_blank_stable_id_with_name() -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["documents"][0]["stable_id"] = ""

    with pytest.raises(CommunicationRenderError, match=r"documents\[0\]\.stable_id"):
        adapt_store(data, json.loads(PATHS.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "location,value,error_paths",
    [
        pytest.param(
            ("documents", 1), {}, ("/documents/1/name", "documents[1].name"), id="missing-identity"
        ),
        pytest.param(
            ("documents", 1, "name"),
            " \t",
            ("/documents/1/name", "documents[1].name"),
            id="blank-fallback-identity",
        ),
        pytest.param(
            ("documents", 1, "name"),
            9,
            ("/documents/1/name", "documents[1].name"),
            id="nontext-fallback-identity",
        ),
        pytest.param(
            ("documents", 1, "stable_id"),
            "",
            ("/documents/1/stable_id", "documents[1].stable_id"),
            id="blank-explicit-identity",
        ),
        pytest.param(
            ("documents", 1, "stable_id"),
            " \t",
            ("/documents/1/stable_id", "documents[1].stable_id"),
            id="whitespace-only-explicit-identity",
        ),
        pytest.param(
            ("documents", 1, "stable_id"),
            None,
            ("/documents/1/stable_id", "documents[1].stable_id"),
            id="null-explicit-identity",
        ),
        pytest.param(
            ("entries", 0, "name"),
            " \t",
            ("/entries/0/name", "entries[0].name"),
            id="blank-entry-name",
        ),
        pytest.param(
            ("entries", 0, "name"),
            5,
            ("/entries/0/name", "entries[0].name"),
            id="nontext-entry-name",
        ),
        pytest.param(
            ("entries", 0, "mentions", 0, "text"),
            None,
            ("/entries/0/mentions/0/text", "entries/entry-1/mentions/0.text"),
            id="nontext-mention",
        ),
        pytest.param(
            ("entries", 0, "mentions", 1, "text"),
            False,
            ("/entries/0/mentions/1/text", "entries/entry-1/mentions/1.text"),
            id="nontext-mention-without-evidence",
        ),
        pytest.param(
            ("entries", 0, "pub", "state"),
            " \t",
            ("/entries/0/pub/state", "entries/entry-1/pub detail"),
            id="blank-publication-state-fallback",
        ),
        pytest.param(
            ("entries", 0, "pub", "state"),
            9,
            ("/entries/0/pub/state", "entries/entry-1/pub detail"),
            id="nontext-publication-state-fallback",
        ),
        pytest.param(
            ("entries", 0, "name"), None, None, id="fallback-identity-and-null-entry-name"
        ),
        pytest.param(("entries", 0, "name"), 0, None, id="falsey-legacy-entry-name"),
        pytest.param(("entries", 0, "pub", "detail"), " \t", None, id="blank-publication-detail"),
        pytest.param(
            ("documents", 1),
            {"stable_id": " legacy-doc ", "name": 9, "date": 20250101},
            None,
            id="explicit-identity-and-legacy-fields",
        ),
    ],
)
def test_validator_and_renderer_agree_on_document_fields(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    location: tuple[str | int, ...],
    value: object,
    error_paths: tuple[str, str] | None,
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    # Mutate an uncited document so broken evidence references cannot mask the gap.
    # Preserve significant whitespace in the identity used by the path mapping.
    legacy_identity = " legacy-doc "
    data["documents"].append({"name": legacy_identity})
    entry = data["entries"][0]
    entry.update(name="", thesis=17)
    entry["mentions"][0]["text"] = " \t"
    # An unsourced mention may omit text, but explicit non-string text still fails.
    entry["mentions"].append({"q": entry["mentions"][0]["q"]})
    entry["pub"]["detail"] = 42
    target = data
    for part in location[:-1]:
        target = target[part]
    target[location[-1]] = value
    store_path = tmp_path / "store.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    paths[legacy_identity] = "/synthetic/legacy.pdf"
    paths_path = tmp_path / "paths.json"
    paths_path.write_text(json.dumps(paths), encoding="utf-8")
    html_path = tmp_path / "hub.html"
    render_args = [
        "--store",
        str(store_path),
        "--document-paths",
        str(paths_path),
        "--out",
        str(html_path),
    ]
    # Call the adapter directly so the validator cannot short-circuit its own check.
    fixture = json.loads(store_path.read_text(encoding="utf-8"))
    if error_paths is not None:
        validator_path, adapter_path = error_paths
        with pytest.raises(CommunicationRenderError) as raised:
            adapt_store(fixture, paths)
        assert str(raised.value).startswith(f"{adapter_path} must be ")
        status = validate_main([str(store_path)])
        output = capsys.readouterr().out
        assert status == 1, output
        assert f" {validator_path}: " in output
        assert "string" in output
        assert html_main(render_args) == 2
        assert f"store validation: {validator_path}: " in capsys.readouterr().err
        assert not html_path.exists()
    else:
        assert validate_main([str(store_path)]) == 0
        assert capsys.readouterr().out == "structured store valid\n"
        adapted = adapt_store(fixture, paths)
        assert [(document.stable_id, document.path) for document in adapted.documents] == [
            ("doc-1", paths["doc-1"]),
            (legacy_identity, "/synthetic/legacy.pdf"),
        ]
        assert [(record.section, record.text) for record in adapted.records] == [
            ("entry-1", " \t"),
            ("entry-1", "COMPLETED"),
        ]
        assert html_main(render_args) == 0
        html = html_path.read_text(encoding="utf-8")
        assert "COMPLETED" in html
        assert "file:///synthetic/source%20document.pdf#page=3" in html
        assert "file:///synthetic/source%20document.pdf#page=4" in html


@pytest.mark.parametrize("pointer_path", [("mentions", 0, "src"), ("pub", "src")])
@pytest.mark.parametrize("page_location", ["page", "locator"])
@pytest.mark.parametrize("page", [-1, 0, 3.0, None, True, False])
def test_validator_rejects_invalid_evidence_page_values(
    tmp_path: Path,
    pointer_path: tuple[str | int, ...],
    page_location: str,
    page: int | float | bool | None,
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    pointer = data["entries"][0]
    for part in pointer_path:
        pointer = pointer[part]
    pointer.pop("page", None)
    if page_location == "locator":
        pointer["locator"] = {} if page is None else {"page": page}
    elif page is not None:
        pointer["page"] = page
    store_path = tmp_path / "invalid-page.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)
    pointer_json_path = (
        "/entries/0/mentions/0/src" if pointer_path[0] == "mentions" else "/entries/0/pub/src"
    )
    page_json_path = pointer_json_path + (
        "/locator/page" if page_location == "locator" else "/page"
    )
    assert not report.valid
    assert any(
        issue.code == "invalid-evidence-page"
        and issue.path == page_json_path
        and issue.message == "positive one-based evidence page required"
        for issue in report.issues
    )


def test_missing_page_fails_validation_before_projection(tmp_path: Path) -> None:
    for pointer_path in (("mentions", 0, "src"), ("pub", "src")):
        data = json.loads(STORE.read_text(encoding="utf-8"))
        pointer = data["entries"][0]
        for part in pointer_path:
            pointer = pointer[part]
        del pointer["page"]
        without_page = tmp_path / f"missing-page-{pointer_path[0]}.json"
        without_page.write_text(json.dumps(data), encoding="utf-8")
        assert not validate_store(without_page).valid
        out = tmp_path / f"hub-{pointer_path[0]}.html"
        assert (
            html_main(
                ["--store", str(without_page), "--document-paths", str(PATHS), "--out", str(out)]
            )
            == 2
        )
        assert not out.exists()


def _slide_body(pptx: bytes) -> str:
    slide = Presentation(BytesIO(pptx)).slides[0]
    title = slide.shapes.title
    return " ".join(
        shape.text for shape in slide.shapes if shape != title and getattr(shape, "text", "")
    )


def test_carried_slide_keeps_record_after_entry_insert_and_mention_reorder() -> None:
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    manifest = DeckManifest.from_mapping(json.loads(MANIFEST.read_text(encoding="utf-8")))
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["entries"][0]["mentions"].append(
        {"q": "2025Q1", "entry_id": "entry-1", "text": "Capital of $30B"}
    )
    first, first_summary = build_deck(TEMPLATE, manifest, adapt_store(data, paths))
    assert first_summary.slides_built == 1
    assert _slide_body(first) == "Capital of $36B"

    edition = deepcopy(data)
    edition["entries"][0]["mentions"].reverse()
    edition["entries"].insert(
        0,
        {
            "id": "entry-0",
            "name": "Capital",
            "first": "2025Q2",
            "mentions": [{"q": "2025Q2", "text": "Different entry content"}],
        },
    )
    second, summary = build_deck(TEMPLATE, manifest, adapt_store(edition, paths), prior=manifest)
    assert summary.slides_carried == 1
    assert summary.slides_missing_source == 0
    assert _slide_body(second) == "Capital of $36B"


def test_mention_ids_are_content_keyed_and_order_independent() -> None:
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    data = json.loads(STORE.read_text(encoding="utf-8"))
    src = data["entries"][0]["mentions"][0]["src"]
    data["entries"][0]["mentions"] = [
        {"q": "2025Q1", "text": "Same text", "src": dict(src)},
        {"q": "2025Q2", "text": "Same text", "src": dict(src)},
        {"q": "2025Q2", "text": "Same text", "src": {**src, "page": 5}},
        {"q": "2025Q2", "text": "Same text"},
    ]
    assert all("evidence_id" not in m.get("src", {}) for m in data["entries"][0]["mentions"])

    def mention_ids(store: dict) -> dict[tuple[str, int | None], str]:
        return {
            (record.period, record.evidence[0].page if record.evidence else None): record.record_id
            for record in adapt_store(store, paths).records
            if "/mention/" in record.record_id
        }

    forward = mention_ids(data)
    assert len(set(forward.values())) == 4
    assert all(key.startswith("entry-1/mention/") for key in forward.values())
    reordered = deepcopy(data)
    reordered["entries"][0]["mentions"].reverse()
    assert mention_ids(reordered) == forward

    duplicate = deepcopy(data)
    duplicate["entries"][0]["mentions"].append(dict(data["entries"][0]["mentions"][1]))
    with pytest.raises(
        CommunicationRenderError,
        match=r"record ID collision .*entries\[0\]\.mentions\[1\] and entries\[0\]\.mentions\[4\]",
    ):
        adapt_store(duplicate, paths)


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_positional_manifest_source_fails_before_publication(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], existing: bool, force: bool
) -> None:
    manifest = tmp_path / "positional.json"
    manifest.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": "capital",
                        "title": "Capital",
                        "layout": "Title and Content",
                        "source": "record:entry-0-mention-0",
                        "allow_empty": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "deck.pptx"
    if existing:
        output.write_bytes(b"preserve existing output")
    args = _diagnostic_args(output, manifest) + (["--force"] if force else [])
    assert pptx_main(args) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "slide_id 'capital'" in captured.err
    assert "'record:entry-0-mention-0' is a retired positional record ID" in captured.err
    assert output.read_bytes() == b"preserve existing output" if existing else not output.exists()
    with pytest.raises(DeckBuildError, match="retired positional"):
        build_deck(
            TEMPLATE,
            DeckManifest.from_mapping(json.loads(manifest.read_text(encoding="utf-8"))),
            adapt_profile(STORE, PATHS),
        )


def test_blank_unsourced_mention_is_skipped(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["entries"] = [
        {
            "id": "solo",
            "name": "Solo",
            "first": "2025-Q1",
            "mentions": [{"q": "2025-Q1", "text": "   "}],
        }
    ]
    store_path = tmp_path / "no-renderable-content.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "no-renderable-content" and issue.path == "/entries"
        for issue in report.issues
    )
    with pytest.raises(CommunicationRenderError, match="no renderable entry text"):
        adapt_store(data, json.loads(PATHS.read_text(encoding="utf-8")))


def test_non_object_manifest_exits_with_diagnostic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = tmp_path / "array-manifest.json"
    manifest.write_text("[]", encoding="utf-8")
    out = tmp_path / "deck.pptx"
    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(manifest),
                "--template",
                str(TEMPLATE),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()
    assert "manifest must be a JSON object" in capsys.readouterr().err


@pytest.mark.parametrize("template_contents", [None, b"not a PowerPoint package"])
def test_invalid_template_exits_with_diagnostic_without_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    template_contents: bytes | None,
) -> None:
    template = tmp_path / "invalid-template.pptx"
    if template_contents is not None:
        template.write_bytes(template_contents)
    out = tmp_path / "deck.pptx"

    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(template),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()
    assert "render-pptx-deck: Package not found" in capsys.readouterr().err


def test_validator_rejects_cross_entry_mention_id(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    second = deepcopy(data["entries"][0])
    second["id"] = "other"
    second["mentions"] = []
    data["entries"].append(second)
    data["entries"][0]["mentions"][0]["entry_id"] = "other"
    store_path = tmp_path / "cross-entry.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    report = validate_store(store_path)

    assert not report.valid
    assert any(
        issue.code == "cross-entry-mention"
        and issue.path == "/entries/0/mentions/0/entry_id"
        and "'other'" in issue.message
        and "enclosing entry id" in issue.message
        for issue in report.issues
    )


def test_cross_entry_mention_is_not_silently_reassigned(tmp_path: Path) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    second = deepcopy(data["entries"][0])
    second["id"] = "other"
    second["mentions"] = []
    data["entries"].append(second)
    data["entries"][0]["mentions"][0]["entry_id"] = "other"
    store_path = tmp_path / "cross-entry.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    assert not validate_store(store_path).valid
    with pytest.raises(CommunicationRenderError, match="names another entry"):
        adapt_store(data, json.loads(PATHS.read_text(encoding="utf-8")))


def test_memo_requires_reviewed_rows_and_distinct_periods(tmp_path: Path) -> None:
    out = tmp_path / "memo.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()
    overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    overlay["period_prior"] = overlay["period_current"]
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(overlay), encoding="utf-8")
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(path),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()


def test_docx_rejects_communication_options_with_legacy_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "memo.docx"

    assert (
        docx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(MEMO),
                "--out",
                str(out),
            ]
        )
        == 2
    )
    assert not out.exists()
    error = capsys.readouterr().err
    assert "--profile communication-synthesis" in error
    assert "document-path mappings" in error


def test_no_material_change_and_existing_output_are_preserved(tmp_path: Path) -> None:
    overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    overlay["changes"][0]["tier"] = "T3"
    path = tmp_path / "overlay.json"
    path.write_text(json.dumps(overlay), encoding="utf-8")
    docx = tmp_path / "memo.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--memo-overlay",
                str(path),
                "--out",
                str(docx),
            ]
        )
        == 2
    )
    assert not docx.exists()

    html = tmp_path / "hub.html"
    html.write_text("existing", encoding="utf-8")
    args = ["--store", str(STORE), "--document-paths", str(PATHS), "--out", str(html)]
    assert html_main(args) == 2
    assert html.read_text(encoding="utf-8") == "existing"
    assert html_main(args + ["--force"]) == 0
    assert "Capital of $36B" in html.read_text(encoding="utf-8")


def test_force_cannot_replace_a_mapped_source_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"original source")
    mapping = tmp_path / "paths.json"
    mapping.write_text(json.dumps({"doc-1": str(source)}), encoding="utf-8")

    command_args = (
        (
            html_main,
            ["--store", str(STORE), "--document-paths", str(mapping)],
        ),
        (
            pptx_main,
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(mapping),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(TEMPLATE),
            ],
        ),
        (
            docx_main,
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(STORE),
                "--document-paths",
                str(mapping),
                "--memo-overlay",
                str(MEMO),
            ],
        ),
    )
    for command, args in command_args:
        assert command([*args, "--out", str(source), "--force"]) == 2
        assert source.read_bytes() == b"original source"

    errors = capsys.readouterr().err
    assert errors.count("output path aliases a rendering input") == 3


def test_force_cannot_replace_mapped_source_identity_alias(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "source.pdf"
    source.write_bytes(b"original source")
    alias = _identity_alias_path(source, "SOURCE.PDF")
    mapping = tmp_path / "paths.json"
    mapping.write_text(json.dumps({"doc-1": str(source)}), encoding="utf-8")

    for command, extra in (
        (html_main, []),
        (
            pptx_main,
            ["--manifest", str(MANIFEST), "--template", str(TEMPLATE)],
        ),
        (
            docx_main,
            [
                "--profile",
                "communication-synthesis",
                "--memo-overlay",
                str(MEMO),
            ],
        ),
    ):
        capsys.readouterr()
        assert (
            command(
                [
                    "--store",
                    str(STORE),
                    "--document-paths",
                    str(mapping),
                    *extra,
                    "--out",
                    str(alias),
                    "--force",
                ]
            )
            == 2
        )
        assert source.read_bytes() == b"original source"
        if command is pptx_main:
            assert capsys.readouterr().out == ""


def test_force_cannot_replace_a_static_deck_asset(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    asset = tmp_path / "slide.txt"
    asset.write_text("Reviewed static slide copy", encoding="utf-8")
    template = tmp_path / "template.pptx"
    shutil.copyfile(TEMPLATE, template)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": "static-slide",
                        "title": "Static slide",
                        "layout": "Title and Content",
                        "source": "static:slide.txt",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(manifest),
                "--template",
                str(template),
                "--out",
                str(asset),
                "--force",
            ]
        )
        == 2
    )
    assert asset.read_text(encoding="utf-8") == "Reviewed static slide copy"
    assert "output path aliases a rendering input" in capsys.readouterr().err


def test_force_cannot_replace_template_identity_alias(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    template = tmp_path / "template.pptx"
    shutil.copyfile(TEMPLATE, template)
    alias = _identity_alias_path(template, "TEMPLATE.PPTX")

    assert (
        pptx_main(
            [
                "--store",
                str(STORE),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(template),
                "--out",
                str(alias),
                "--force",
            ]
        )
        == 2
    )
    assert template.read_bytes() == TEMPLATE.read_bytes()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "output path aliases a rendering input" in captured.err


def test_native_pages_legacy_one_based_input_unchanged():
    data = json.loads(STORE.read_text(encoding="utf-8"))
    original = deepcopy(data)
    adapted = adapt_store(data, json.loads(PATHS.read_text()))
    assert validate_store(STORE).valid
    assert adapted.records[0].evidence[0].page == data["entries"][0]["mentions"][0]["src"]["page"]
    assert adapted.records[2].evidence[0].page == data["entries"][0]["pub"]["src"]["page"]
    assert data == original


def _native_pages_store(page, document_page, pointer_path):
    data = json.loads(STORE.read_text(encoding="utf-8"))
    parent = data["entries"][0]
    for part in pointer_path[:-1]:
        parent = parent[part]
    fact_ref = (
        "entries/entry-1/mentions/0" if pointer_path[0] == "mentions" else "entries/entry-1/pub"
    )
    pointer = project_evidence(parent["src"], fact_ref=fact_ref)
    pointer["locator"]["page"] = page
    if document_page is not None:
        pointer["document_ref"] = {
            "sha256": "a" * 64,
            "doc_key": "manager:test/manager_letter/2026-10-01",
            "doc_type": "manager_letter",
            "page": document_page,
            "text_basis": "native",
        }
    parent["src"] = pointer
    return data, fact_ref


@pytest.mark.parametrize(
    "page,document_page",
    [
        (0, None),
        (2, None),
        (0, 0),
        (2, 2),
        (0, 0.0),
        (2, 2.0),
        (0, 9),
        (9, 0),
        (2, 9.0),
    ],
)
@pytest.mark.parametrize("pointer_path", [("mentions", 0, "src"), ("pub", "src")])
def test_native_pages_render_once_at_adapter_boundary(
    tmp_path: Path, page: int, document_page: int | None, pointer_path: tuple[str | int, ...]
) -> None:
    data, fact_ref = _native_pages_store(page, document_page, pointer_path)
    original = deepcopy(data)
    store_path = tmp_path / "native.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")
    original_bytes = store_path.read_bytes()
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    if document_page is not None and int(page) != int(document_page):
        with pytest.raises(CommunicationRenderError) as caught:
            adapt_store(data, paths)
        assert str(caught.value) == (
            f"{fact_ref}: locator.page={page} conflicts with document_ref.page={document_page}"
        )
        assert isinstance(caught.value.__cause__, ValueError)
    else:
        adapted = adapt_store(data, paths)
        record_index = 0 if pointer_path[0] == "mentions" else 2
        assert adapted.records[record_index].evidence[0].page == page + 1
        assert adapt_store(data, paths) == adapted
        html = tmp_path / "native.html"
        assert (
            html_main(
                ["--store", str(store_path), "--document-paths", str(PATHS), "--out", str(html)]
            )
            == 0
        )
        rendered = html.read_text(encoding="utf-8")
        assert f"file:///synthetic/source%20document.pdf#page={page + 1}" in rendered
        assert f"page {page + 1}:" in rendered
    assert data == original
    assert store_path.read_bytes() == original_bytes


@pytest.mark.parametrize("page,document_page", [(0, 9), (9, 0), (2, 9.0)])
@pytest.mark.parametrize("pointer_path", [("mentions", 0, "src"), ("pub", "src")])
@pytest.mark.parametrize("format_name", ["html", "pptx", "docx"])
@pytest.mark.parametrize("existing_output", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_native_pages_public_commands_preserve_outputs(
    tmp_path, capsys, page, document_page, pointer_path, format_name, existing_output, force
):
    data, _ = _native_pages_store(page, document_page, pointer_path)
    store_path = tmp_path / "conflicting.json"
    store_path.write_text(json.dumps(data))
    original_input = store_path.read_bytes()
    output = tmp_path / f"output.{format_name}"
    original_output = b"previous reviewed artifact bytes"
    if existing_output:
        output.write_bytes(original_output)
    args = ["--store", str(store_path), "--document-paths", str(PATHS), "--out", str(output)]
    if format_name == "pptx":
        command = pptx_main
        args += ["--manifest", str(MANIFEST), "--template", str(TEMPLATE)]
    elif format_name == "docx":
        command = docx_main
        args += ["--profile", "communication-synthesis", "--memo-overlay", str(MEMO)]
    else:
        command = html_main
    if force:
        args.append("--force")
    assert command(args) == 2
    error = capsys.readouterr().err
    pointer_path_text = (
        "/entries/0/mentions/0/src/locator/page"
        if pointer_path[0] == "mentions"
        else "/entries/0/pub/src/locator/page"
    )
    assert pointer_path_text in error
    assert f"locator.page={page}" in error
    assert f"document_ref.page={document_page}" in error
    if existing_output:
        assert output.read_bytes() == original_output
    else:
        assert not output.exists()
    assert store_path.read_bytes() == original_input
    assert set(tmp_path.iterdir()) == ({store_path, output} if existing_output else {store_path})


@pytest.mark.parametrize("page", [-1, True, False, 3.0, None])
def test_native_invalid_pages_fail_validation_and_adapter(tmp_path: Path, page: object) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    pointer = project_evidence(
        data["entries"][0]["mentions"][0]["src"], fact_ref="entries/entry-1/mentions/0"
    )
    pointer["locator"]["page"] = page
    data["entries"][0]["mentions"][0]["src"] = pointer
    store_path = tmp_path / "native-invalid.json"
    store_path.write_text(json.dumps(data))
    report = validate_store(store_path)
    assert any(issue.code == "invalid-evidence-page" for issue in report.issues)
    with pytest.raises(CommunicationRenderError, match="zero-based evidence page required"):
        adapt_store(data, json.loads(PATHS.read_text()))


def _corrected_63b_store(tmp_path: Path) -> Path:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    entry = data["entries"][0]
    entry["thesis"] = "Assets of $63B"
    entry["mentions"][0]["text"] = "Capital of $63B"
    entry["mentions"][0]["src"]["quote"] = "Assets of $63B"
    corrected = tmp_path / "corrected_63b.json"
    corrected.write_text(json.dumps(data), encoding="utf-8")
    return corrected


def _docx_comm_args(store: Path, overlay: Path, out: Path, *extra: str) -> list[str]:
    return [
        "--profile",
        "communication-synthesis",
        "--store",
        str(store),
        "--document-paths",
        str(PATHS),
        "--memo-overlay",
        str(overlay),
        "--out",
        str(out),
        *extra,
    ]


def test_docx_memo_detects_stale_or_unpinned_overlay(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corrected_store = _corrected_63b_store(tmp_path)
    original_sha256 = hashlib.sha256(STORE.read_bytes()).hexdigest()

    # (a1) Overlay pinned via store_sha256 renders cleanly against original $36B store
    # and fails with exit 2 (preserving existing output even with --force) against $63B store.
    sha_overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
    sha_overlay_data["store_sha256"] = original_sha256
    sha_overlay = tmp_path / "overlay_sha_pinned.json"
    sha_overlay.write_text(json.dumps(sha_overlay_data), encoding="utf-8")

    sha_ok = tmp_path / "sha_ok.docx"
    assert docx_main(_docx_comm_args(STORE, sha_overlay, sha_ok, "--strict")) == 0
    assert capsys.readouterr().err == ""
    assert "Assets of $36B" in " ".join(p.text for p in Document(sha_ok).paragraphs)

    sha_prefix_overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
    sha_prefix_overlay_data["store_sha256"] = f"sha256:{original_sha256}"
    sha_prefix_overlay = tmp_path / "overlay_sha_prefix_pinned.json"
    sha_prefix_overlay.write_text(json.dumps(sha_prefix_overlay_data), encoding="utf-8")
    sha_prefix_ok = tmp_path / "sha_prefix_ok.docx"
    assert docx_main(_docx_comm_args(STORE, sha_prefix_overlay, sha_prefix_ok, "--strict")) == 0
    assert capsys.readouterr().err == ""

    for existing_output in (False, True):
        for force in (False, True):
            out = tmp_path / f"sha_stale_{existing_output}_{force}.docx"
            preserved = b"previous reviewed memo bytes"
            if existing_output:
                out.write_bytes(preserved)
            extra = ("--force",) if force else ()
            assert docx_main(_docx_comm_args(corrected_store, sha_overlay, out, *extra)) == 2
            err = capsys.readouterr().err
            assert "store_sha256" in err
            assert "does not match store digest" in err
            assert out.read_bytes() == preserved if existing_output else not out.exists()

    # (a2) Overlay pinned via row record_ids renders cleanly against original $36B store
    # and fails with exit 2 (preserving existing output even with --force) against $63B store.
    record_overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
    record_overlay_data["changes"][0]["record_ids"] = [f"record:{CAPITAL_MENTION}"]
    record_overlay_data["continuity"] = []
    record_overlay = tmp_path / "overlay_record_pinned.json"
    record_overlay.write_text(json.dumps(record_overlay_data), encoding="utf-8")

    record_ok = tmp_path / "record_ok.docx"
    assert docx_main(_docx_comm_args(STORE, record_overlay, record_ok, "--strict")) == 0
    assert capsys.readouterr().err == ""
    assert "Assets of $36B" in " ".join(p.text for p in Document(record_ok).paragraphs)

    for existing_output in (False, True):
        for force in (False, True):
            out = tmp_path / f"record_stale_{existing_output}_{force}.docx"
            preserved = b"previous reviewed memo bytes"
            if existing_output:
                out.write_bytes(preserved)
            extra = ("--force",) if force else ()
            assert docx_main(_docx_comm_args(corrected_store, record_overlay, out, *extra)) == 2
            err = capsys.readouterr().err
            assert CAPITAL_MENTION in err
            assert "absent from render store" in err
            assert out.read_bytes() == preserved if existing_output else not out.exists()

    # (b) Unpinned overlay (communication_memo.json) against $63B store emits a stderr
    # staleness/unpinned warning in default mode and fails with exit 2 before writing
    # output under --strict.
    unpinned_default_out = tmp_path / "unpinned_default.docx"
    assert docx_main(_docx_comm_args(corrected_store, MEMO, unpinned_default_out)) == 0
    default_err = capsys.readouterr().err
    assert "render-docx-memo: warning:" in default_err
    assert "unpinned" in default_err
    assert "$36B" in default_err
    assert "$63B" in default_err
    assert unpinned_default_out.is_file()

    for existing_output in (False, True):
        for force in (False, True):
            out = tmp_path / f"unpinned_strict_{existing_output}_{force}.docx"
            preserved = b"previous reviewed memo bytes"
            if existing_output:
                out.write_bytes(preserved)
            extra = ("--strict", "--force") if force else ("--strict",)
            assert docx_main(_docx_comm_args(corrected_store, MEMO, out, *extra)) == 2
            strict_err = capsys.readouterr().err
            assert "render-docx-memo: warning:" in strict_err
            assert "unpinned" in strict_err
            assert "$36B" in strict_err
            assert "$63B" in strict_err
            assert "strict mode rejects" in strict_err
            assert out.read_bytes() == preserved if existing_output else not out.exists()


def _memo_fixture_copy(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    shutil.copy(MEMO, path)
    return path


def _store_fixture_copy(tmp_path: Path, name: str) -> Path:
    path = tmp_path / name
    shutil.copy(STORE, path)
    return path


def _overlay_pinned_to_store(overlay_path: Path, store_path: Path) -> None:
    data = json.loads(overlay_path.read_text(encoding="utf-8"))
    data["store_sha256"] = hashlib.sha256(store_path.read_bytes()).hexdigest()
    overlay_path.write_text(json.dumps(data), encoding="utf-8")


def test_docx_memo_monetary_sign_preservation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store_path = _store_fixture_copy(tmp_path, "communication_render.json")
    overlay_path = _memo_fixture_copy(tmp_path, "communication_memo.json")
    _overlay_pinned_to_store(overlay_path, store_path)
    original_sha = hashlib.sha256(store_path.read_bytes()).hexdigest()
    assert original_sha == hashlib.sha256(STORE.read_bytes()).hexdigest()

    negative_store = tmp_path / "negative_store.json"
    negative_data = json.loads(store_path.read_text(encoding="utf-8"))
    entry = negative_data["entries"][0]
    entry["thesis"] = "Assets of -$36B"
    entry["mentions"][0]["text"] = "Capital of -$36B"
    entry["mentions"][0]["src"]["quote"] = "Assets of -$36B"
    negative_store.write_text(json.dumps(negative_data), encoding="utf-8")

    opposite_sign_overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    opposite_sign_overlay["changes"][0]["current_text"] = "Assets of -$36B"
    opposite_path = tmp_path / "opposite_sign_overlay.json"
    opposite_path.write_text(json.dumps(opposite_sign_overlay), encoding="utf-8")

    matching_negative_overlay = json.loads(opposite_path.read_text(encoding="utf-8"))
    matching_negative_overlay["changes"][0]["current_text"] = "Assets of $-36B"
    matching_negative_overlay["store_sha256"] = hashlib.sha256(
        negative_store.read_bytes()
    ).hexdigest()
    matching_path = tmp_path / "matching_negative_overlay.json"
    matching_path.write_text(json.dumps(matching_negative_overlay), encoding="utf-8")

    ok_out = tmp_path / "negative_agrees.docx"
    assert docx_main(_docx_comm_args(negative_store, matching_path, ok_out, "--strict")) == 0
    assert capsys.readouterr().err == ""
    assert "Assets of $-36B" in " ".join(p.text for p in Document(ok_out).paragraphs)

    warn_out = tmp_path / "opposite_sign_warn.docx"
    assert docx_main(_docx_comm_args(store_path, opposite_path, warn_out)) == 0
    warn_err = capsys.readouterr().err
    assert "changes[0] ('Capital')" in warn_err
    assert "-$36B" in warn_err
    assert "$36B" in warn_err
    assert warn_out.is_file()
    assert "Assets of -$36B" in " ".join(p.text for p in Document(warn_out).paragraphs)

    for existing_output in (False, True):
        strict_out = tmp_path / f"opposite_strict_{existing_output}.docx"
        preserved = b"previous reviewed memo bytes"
        if existing_output:
            strict_out.write_bytes(preserved)
        assert (
            docx_main(_docx_comm_args(store_path, opposite_path, strict_out, "--strict", "--force"))
            == 2
        )
        strict_err = capsys.readouterr().err
        assert "strict mode rejects" in strict_err
        assert "-$36B" in strict_err
        assert "$36B" in strict_err
        assert strict_out.read_bytes() == preserved if existing_output else not strict_out.exists()

    negative_overlay_positive_store = json.loads(overlay_path.read_text(encoding="utf-8"))
    negative_overlay_positive_store["changes"][0]["current_text"] = "Assets of -$36B"
    neg_overlay_path = tmp_path / "negative_overlay.json"
    neg_overlay_path.write_text(json.dumps(negative_overlay_positive_store), encoding="utf-8")
    neg_warn_out = tmp_path / "negative_overlay_warn.docx"
    assert docx_main(_docx_comm_args(store_path, neg_overlay_path, neg_warn_out)) == 0
    neg_warn_err = capsys.readouterr().err
    assert "-$36B" in neg_warn_err
    assert "$36B" in neg_warn_err

    signed_spellings = [
        "Assets of -$36B",
        "Assets of \u2212$36B",
        "Assets of $-36B",
    ]
    for spelling in signed_spellings:
        overlay_data = json.loads(overlay_path.read_text(encoding="utf-8"))
        overlay_data["changes"][0]["current_text"] = spelling
        spelling_path = tmp_path / "spelling_overlay.json"
        spelling_path.write_text(json.dumps(overlay_data), encoding="utf-8")
        for existing_output in (False, True):
            out = tmp_path / f"spelling_strict_{hash(spelling)}_{existing_output}.docx"
            preserved = b"kept memo"
            if existing_output:
                out.write_bytes(preserved)
            assert (
                docx_main(_docx_comm_args(store_path, spelling_path, out, "--strict", "--force"))
                == 2
            )
            err = capsys.readouterr().err
            assert "-$36B" in err or "$36B" in err
            assert "diverge" in err
            assert out.read_bytes() == preserved if existing_output else not out.exists()

    usd_store = tmp_path / "usd_store.json"
    usd_data = json.loads(store_path.read_text(encoding="utf-8"))
    usd_data["entries"][0]["thesis"] = "Assets of USD 36B"
    usd_data["entries"][0]["mentions"][0]["text"] = "Capital of USD 36B"
    usd_data["entries"][0]["mentions"][0]["src"]["quote"] = "Assets of USD 36B"
    usd_store.write_text(json.dumps(usd_data), encoding="utf-8")

    usd_overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    usd_overlay["store_sha256"] = hashlib.sha256(usd_store.read_bytes()).hexdigest()
    usd_overlay["changes"][0]["current_text"] = "Assets of USD -36B"
    usd_overlay_path = tmp_path / "usd_negative_overlay.json"
    usd_overlay_path.write_text(json.dumps(usd_overlay), encoding="utf-8")
    usd_strict = tmp_path / "usd_strict.docx"
    assert docx_main(_docx_comm_args(usd_store, usd_overlay_path, usd_strict, "--strict")) == 2
    usd_err = capsys.readouterr().err
    assert "USD -36B" in usd_err
    assert "USD 36B" in usd_err

    usd_negative_store = tmp_path / "usd_negative_store.json"
    usd_negative_data = json.loads(usd_store.read_text(encoding="utf-8"))
    usd_negative_data["entries"][0]["thesis"] = "Assets of USD -36B"
    usd_negative_data["entries"][0]["mentions"][0]["text"] = "Capital of USD -36B"
    usd_negative_data["entries"][0]["mentions"][0]["src"]["quote"] = "Assets of USD -36B"
    usd_negative_store.write_text(json.dumps(usd_negative_data), encoding="utf-8")

    usd_agree = json.loads(usd_overlay_path.read_text(encoding="utf-8"))
    usd_agree["store_sha256"] = hashlib.sha256(usd_negative_store.read_bytes()).hexdigest()
    usd_agree["changes"][0]["current_text"] = "Assets of USD \u221236B"
    usd_agree_path = tmp_path / "usd_agree_overlay.json"
    usd_agree_path.write_text(json.dumps(usd_agree), encoding="utf-8")
    usd_ok = tmp_path / "usd_ok.docx"
    assert docx_main(_docx_comm_args(usd_negative_store, usd_agree_path, usd_ok, "--strict")) == 0
    assert capsys.readouterr().err == ""

    range_store = json.loads(store_path.read_text(encoding="utf-8"))
    range_store["entries"][0]["mentions"][0]["text"] = "Capital range $30B-$36B"
    range_store["entries"][0]["mentions"][0]["src"]["quote"] = "Capital range $30B-$36B"
    range_store_path = tmp_path / "range_store.json"
    range_store_path.write_text(json.dumps(range_store), encoding="utf-8")

    range_overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    range_overlay["store_sha256"] = hashlib.sha256(range_store_path.read_bytes()).hexdigest()
    range_overlay["changes"][0]["current_text"] = "Assets grew from $30B-$36B"
    range_overlay_path = tmp_path / "range_overlay.json"
    range_overlay_path.write_text(json.dumps(range_overlay), encoding="utf-8")
    range_ok = tmp_path / "range_ok.docx"
    assert (
        docx_main(_docx_comm_args(range_store_path, range_overlay_path, range_ok, "--strict")) == 0
    )
    assert capsys.readouterr().err == ""

    continuity_overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    continuity_overlay["changes"] = []
    continuity_overlay["continuity"][0] = {
        "canonical_section": "Capital",
        "prior_text": "year-over-year $36B",
        "current_text": "year-over-year $36B",
    }
    continuity_path = tmp_path / "continuity_sign_overlay.json"
    continuity_path.write_text(json.dumps(continuity_overlay), encoding="utf-8")
    continuity_ok = tmp_path / "continuity_sign_ok.docx"
    assert (
        docx_main(
            _docx_comm_args(
                store_path, continuity_path, continuity_ok, "--kind", "continuity", "--strict"
            )
        )
        == 0
    )
    assert capsys.readouterr().err == ""

    continuity_opposite = json.loads(continuity_path.read_text(encoding="utf-8"))
    continuity_opposite["continuity"][0]["current_text"] = "Assets of -$36B"
    continuity_opposite_path = tmp_path / "continuity_opposite_overlay.json"
    continuity_opposite_path.write_text(json.dumps(continuity_opposite), encoding="utf-8")
    continuity_warn = tmp_path / "continuity_opposite_warn.docx"
    assert (
        docx_main(
            _docx_comm_args(
                store_path,
                continuity_opposite_path,
                continuity_warn,
                "--kind",
                "continuity",
            )
        )
        == 0
    )
    continuity_warn_err = capsys.readouterr().err
    assert "continuity[0] ('Capital')" in continuity_warn_err
    assert "-$36B" in continuity_warn_err
    assert "$36B" in continuity_warn_err

    continuity_strict = tmp_path / "continuity_opposite_strict.docx"
    continuity_strict.write_bytes(b"prior continuity")
    assert (
        docx_main(
            _docx_comm_args(
                store_path,
                continuity_opposite_path,
                continuity_strict,
                "--kind",
                "continuity",
                "--strict",
                "--force",
            )
        )
        == 2
    )
    assert "strict mode rejects" in capsys.readouterr().err
    assert continuity_strict.read_bytes() == b"prior continuity"

    assert _extract_monetary_figures("Assets of USD -36B") == {"USD -36B"}
    assert _extract_monetary_figures("$30B-$36B") == {"$30B", "$36B"}
    assert _extract_monetary_figures("year-over-year $36B") == {"$36B"}
    assert _extract_monetary_figures("Assets of -$36B") == {"-$36B"}
    assert _extract_monetary_figures("Assets of \u2212$36B") == {"-$36B"}
    assert _extract_monetary_figures("Assets of $-36B") == {"-$36B"}
    assert _extract_monetary_figures("Assets - $36B") == {"$36B"}
    assert _extract_monetary_figures("$30B - $36B") == {"$30B", "$36B"}
    assert _extract_monetary_figures("- $36B") == {"$36B"}


def test_docx_memo_continuity_and_source_provenance_handled_uniformly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corrected_store = _corrected_63b_store(tmp_path)

    # Continuity row citing a missing record via source fails before publication.
    missing_source_overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    missing_source_overlay["continuity"][0]["source"] = f"record:{CAPITAL_MENTION}"
    missing_source_path = tmp_path / "missing_continuity_source.json"
    missing_source_path.write_text(json.dumps(missing_source_overlay), encoding="utf-8")

    out = tmp_path / "continuity_missing.docx"
    out.write_bytes(b"existing continuity")
    assert (
        docx_main(
            _docx_comm_args(
                corrected_store, missing_source_path, out, "--kind", "continuity", "--force"
            )
        )
        == 2
    )
    err = capsys.readouterr().err
    assert "continuity[0]" in err
    assert CAPITAL_MENTION in err
    assert out.read_bytes() == b"existing continuity"

    # Continuity row matching store entry by entry id ('entry-1') warns on divergence in
    # default mode and fails under --strict even if store_sha256 matches the new store.
    divergent_continuity = json.loads(MEMO.read_text(encoding="utf-8"))
    divergent_continuity["store_sha256"] = hashlib.sha256(corrected_store.read_bytes()).hexdigest()
    divergent_continuity["changes"][0]["current_text"] = "Assets of $63B"
    divergent_continuity["continuity"][0] = {
        "canonical_section": "entry-1",
        "prior_text": "Assets of $30B",
        "current_text": "Assets of $36B",
    }
    divergent_path = tmp_path / "divergent_continuity.json"
    divergent_path.write_text(json.dumps(divergent_continuity), encoding="utf-8")

    cont_ok = tmp_path / "continuity_warn.docx"
    assert (
        docx_main(_docx_comm_args(corrected_store, divergent_path, cont_ok, "--kind", "continuity"))
        == 0
    )
    warn_err = capsys.readouterr().err
    assert "continuity[0] ('entry-1')" in warn_err
    assert "$36B" in warn_err
    assert "$63B" in warn_err
    assert cont_ok.is_file()

    cont_strict = tmp_path / "continuity_strict.docx"
    assert (
        docx_main(
            _docx_comm_args(
                corrected_store, divergent_path, cont_strict, "--kind", "continuity", "--strict"
            )
        )
        == 2
    )
    assert "strict mode rejects" in capsys.readouterr().err
    assert not cont_strict.exists()


def test_docx_memo_nonmonetary_divergence_and_partial_pinning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["entries"].append(
        {
            "id": "entry-2",
            "name": "Governance",
            "first": "2025Q1",
            "last": "2025Q2",
            "thesis": "Policy revoked",
            "mentions": [],
        }
    )
    store_path = tmp_path / "governance_store.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    # Pinned via store_sha256, but Governance prose diverged ("Policy unchanged" vs "Policy revoked").
    overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    overlay["store_sha256"] = hashlib.sha256(store_path.read_bytes()).hexdigest()
    overlay_path = tmp_path / "governance_overlay.json"
    overlay_path.write_text(json.dumps(overlay), encoding="utf-8")

    out_warn = tmp_path / "gov_warn.docx"
    assert docx_main(_docx_comm_args(store_path, overlay_path, out_warn)) == 0
    warn_err = capsys.readouterr().err
    assert "continuity[0] ('Governance')" in warn_err
    assert "diverges from matching store record text" in warn_err
    assert out_warn.is_file()

    out_strict = tmp_path / "gov_strict.docx"
    assert docx_main(_docx_comm_args(store_path, overlay_path, out_strict, "--strict")) == 2
    assert not out_strict.exists()
    capsys.readouterr()

    # Partial row pinning without store_sha256 flags the unpinned continuity row.
    partial = json.loads(MEMO.read_text(encoding="utf-8"))
    partial["changes"][0]["source"] = f"record:{CAPITAL_MENTION}"
    partial["continuity"][0]["current_text"] = "Policy revoked"
    partial_path = tmp_path / "partial_overlay.json"
    partial_path.write_text(json.dumps(partial), encoding="utf-8")

    partial_out = tmp_path / "partial_strict.docx"
    assert docx_main(_docx_comm_args(store_path, partial_path, partial_out, "--strict")) == 2
    partial_err = capsys.readouterr().err
    assert "unpinned" in partial_err
    assert "continuity[0]" in partial_err
    assert not partial_out.exists()

    # Row omitting monetary figures warns when store records cite $36B, unless it matches
    # a non-monetary record such as the publication entry.
    omits_figure = json.loads(MEMO.read_text(encoding="utf-8"))
    omits_figure["store_sha256"] = hashlib.sha256(STORE.read_bytes()).hexdigest()
    omits_figure["changes"][0]["current_text"] = "Capital position reviewed"
    omits_path = tmp_path / "omits_figure.json"
    omits_path.write_text(json.dumps(omits_figure), encoding="utf-8")
    omits_out = tmp_path / "omits_figure.docx"
    assert docx_main(_docx_comm_args(STORE, omits_path, omits_out)) == 0
    assert "omits store monetary figures [$36B]" in capsys.readouterr().err

    pub_match = json.loads(MEMO.read_text(encoding="utf-8"))
    pub_match["store_sha256"] = hashlib.sha256(STORE.read_bytes()).hexdigest()
    pub_match["changes"][0]["current_text"] = "Quarterly letter published"
    pub_match_path = tmp_path / "pub_match.json"
    pub_match_path.write_text(json.dumps(pub_match), encoding="utf-8")
    pub_match_out = tmp_path / "pub_match.docx"
    assert docx_main(_docx_comm_args(STORE, pub_match_path, pub_match_out, "--strict")) == 0
    assert capsys.readouterr().err == ""


def test_docx_memo_rejects_strict_with_legacy_and_malformed_provenance(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    legacy_out = tmp_path / "legacy.docx"
    assert (
        docx_main(
            [
                "--store",
                str(FIXTURES / "consultant_change_minimal.json"),
                "--out",
                str(legacy_out),
                "--strict",
            ]
        )
        == 2
    )
    assert "--strict" in capsys.readouterr().err
    assert not legacy_out.exists()

    data, paths = load_profile(STORE, PATHS)
    render_store = adapt_store(data, paths)

    bad_sha = json.loads(MEMO.read_text(encoding="utf-8"))
    bad_sha["store_sha256"] = "sha256:   "
    bad_sha_path = tmp_path / "bad_sha.json"
    bad_sha_path.write_text(json.dumps(bad_sha), encoding="utf-8")
    with pytest.raises(CommunicationRenderError, match="memo store_sha256"):
        adapt_memo(data, bad_sha_path, store_sha256="a" * 64, render_store=render_store)

    pinned_sha = json.loads(MEMO.read_text(encoding="utf-8"))
    pinned_sha["store_sha256"] = hashlib.sha256(STORE.read_bytes()).hexdigest()
    pinned_sha_path = tmp_path / "pinned_sha.json"
    pinned_sha_path.write_text(json.dumps(pinned_sha), encoding="utf-8")
    with pytest.raises(CommunicationRenderError, match="no store digest was provided"):
        adapt_memo(data, pinned_sha_path)

    bad_ids = json.loads(MEMO.read_text(encoding="utf-8"))
    bad_ids["changes"][0]["record_ids"] = "not-a-list"
    bad_ids_path = tmp_path / "bad_ids.json"
    bad_ids_path.write_text(json.dumps(bad_ids), encoding="utf-8")
    with pytest.raises(CommunicationRenderError, match="must be an array"):
        adapt_memo(data, bad_ids_path, render_store=render_store)

    empty_prefix = json.loads(MEMO.read_text(encoding="utf-8"))
    empty_prefix["changes"][0]["source"] = "record:   "
    empty_prefix_path = tmp_path / "empty_prefix.json"
    empty_prefix_path.write_text(json.dumps(empty_prefix), encoding="utf-8")
    with pytest.raises(CommunicationRenderError, match="must name a record ID"):
        adapt_memo(data, empty_prefix_path, render_store=render_store)

    missing_store_arg = json.loads(MEMO.read_text(encoding="utf-8"))
    missing_store_arg["changes"][0]["record_ids"] = [CAPITAL_MENTION]
    missing_store_arg_path = tmp_path / "missing_store_arg.json"
    missing_store_arg_path.write_text(json.dumps(missing_store_arg), encoding="utf-8")
    with pytest.raises(CommunicationRenderError, match="no adapted store was provided"):
        adapt_memo(data, missing_store_arg_path)


def test_html_hub_renders_fund_themes_gaps_and_missing_periods(tmp_path: Path) -> None:
    from html.parser import HTMLParser

    class _HubParser(HTMLParser):
        def __init__(self, source: str) -> None:
            super().__init__(convert_charrefs=True)
            self.table_headers: dict[str, list[str]] = {}
            self.section_text: dict[str, list[str]] = {}
            self._current_table: str | None = None
            self._in_thead = False
            self._in_th = False
            self._th_buf: list[str] = []
            self._active_ids: list[str] = []
            self._tag_stack: list[tuple[str, str | None]] = []
            self.feed(source)

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            attr_map = dict(attrs)
            elem_id = attr_map.get("id")
            self._tag_stack.append((tag, elem_id))
            if elem_id:
                self._active_ids.append(elem_id)
                self.section_text.setdefault(elem_id, [])
            if tag == "table":
                self._current_table = elem_id
                if elem_id:
                    self.table_headers.setdefault(elem_id, [])
            elif tag == "thead":
                self._in_thead = True
            elif tag == "th" and self._in_thead:
                self._in_th = True
                self._th_buf = []

        def handle_endtag(self, tag: str) -> None:
            if tag == "th" and self._in_th:
                if self._current_table:
                    self.table_headers[self._current_table].append("".join(self._th_buf).strip())
                self._in_th = False
                self._th_buf = []
            elif tag == "thead":
                self._in_thead = False
            elif tag == "table":
                self._current_table = None
            while self._tag_stack:
                popped_tag, elem_id = self._tag_stack.pop()
                if elem_id and self._active_ids and self._active_ids[-1] == elem_id:
                    self._active_ids.pop()
                if popped_tag == tag:
                    break

        def handle_data(self, data: str) -> None:
            if self._in_th:
                self._th_buf.append(data)
            if data.strip():
                for elem_id in self._active_ids:
                    self.section_text[elem_id].append(data.strip())

    # Shape 1: fund.name (with HTML special chars, no manager), 2025Q2 missing from records,
    # themes with desc/periods/extra key, gap with period/reason/severity.
    shape1 = {
        "fund": {"name": "Alpha Growth Fund <A&B>"},
        "periods": [
            {"id": "2025Q3", "sort": 3},
            {"id": "2025Q1", "sort": 1},
            {"id": "2025Q2", "sort": 2},
        ],
        "entries": [
            {
                "id": "entry-1",
                "name": "Capital",
                "first": "2025Q1",
                "last": "2025Q3",
                "thesis": "Assets of $36B",
                "mentions": [
                    {
                        "q": "2025Q1",
                        "entry_id": "entry-1",
                        "text": "Q1 capital update",
                        "src": {
                            "stable_id": "doc-1",
                            "page": 2,
                            "quote": "Q1 update",
                            "method": "parser",
                        },
                    },
                    {
                        "q": "2025Q3",
                        "entry_id": "entry-1",
                        "text": "Q3 capital update",
                        "src": {
                            "stable_id": "doc-1",
                            "page": 5,
                            "quote": "Q3 update",
                            "method": "parser",
                        },
                    },
                ],
            }
        ],
        "themes": [
            {
                "id": "theme-1",
                "name": "Capital Deployment",
                "desc": "Steady pace across Q1 & Q3",
                "periods": ["2025Q1", "2025Q3"],
            },
            {
                "id": "theme-2",
                "name": "Fee Alignment",
                "desc": "Fee step-down discussed",
                "periods": ["2025Q3"],
                "owner": "Operations",
            },
        ],
        "documents": [{"name": "doc-1", "date": "2025-01-01"}],
        "gaps": [
            {
                "period": "2025Q2",
                "reason": "Quarterly letter not received from manager",
                "severity": "high",
            }
        ],
    }
    shape1_path = tmp_path / "shape1.json"
    shape1_path.write_text(json.dumps(shape1), encoding="utf-8")
    assert validate_store(shape1_path).valid

    for view in ("list", "grid"):
        out_path = tmp_path / f"shape1_{view}.html"
        assert (
            html_main(
                [
                    "--store",
                    str(shape1_path),
                    "--document-paths",
                    str(PATHS),
                    "--view",
                    view,
                    "--out",
                    str(out_path),
                ]
            )
            == 0
        )
        raw_html = out_path.read_text(encoding="utf-8")
        assert "<A&B>" not in raw_html
        assert "&lt;A&amp;B&gt;" in raw_html
        assert "<h1>Alpha Growth Fund &lt;A&amp;B&gt;</h1>" in raw_html
        assert "http://" not in raw_html and "https://" not in raw_html

        parsed = _HubParser(raw_html)
        fund_text = " ".join(parsed.section_text["fund-info"])
        assert "Alpha Growth Fund <A&B>" in fund_text
        assert "Manager:" not in fund_text

        themes_text = " ".join(parsed.section_text["themes-table"])
        assert "Capital Deployment" in themes_text
        assert "Steady pace across Q1 & Q3" in themes_text
        assert "2025Q1, 2025Q3" in themes_text
        assert "Fee Alignment" in themes_text
        assert "Fee step-down discussed" in themes_text
        assert "Operations" in themes_text

        gaps_text = " ".join(parsed.section_text["gaps-table"])
        assert "2025Q2" in gaps_text
        assert "Quarterly letter not received from manager" in gaps_text
        assert "high" in gaps_text

        assert 'id="themes-section"' in raw_html
        assert 'id="gaps-section"' in raw_html
        if view == "list":
            assert 'id="record-list"' in raw_html
            assert 'id="section-grid"' not in raw_html
        if view == "grid":
            assert parsed.table_headers["section-grid"] == [
                "Section",
                "2025Q1",
                "2025Q2",
                "2025Q3",
            ]

    # Shape 2: fund.name with manager, custom --title, theme omitting desc,
    # gaps using q/detail/note and arbitrary attributes (including a gap with no period).
    shape2 = {
        "fund": {"name": "Summit Credit Partners", "manager": "Summit Capital Management"},
        "periods": [
            {"id": "2025Q1", "sort": 1},
            {"id": "2025Q2", "sort": 2},
            {"id": "2025Q3", "sort": 3},
        ],
        "entries": [
            {
                "id": "entry-1",
                "name": "Liquidity",
                "first": "2025Q1",
                "last": "2025Q3",
                "mentions": [
                    {
                        "q": "2025Q1",
                        "entry_id": "entry-1",
                        "text": "Q1 liquidity adequate",
                        "src": {
                            "stable_id": "doc-1",
                            "page": 1,
                            "quote": "Adequate liquidity",
                            "method": "parser",
                        },
                    },
                    {
                        "q": "2025Q3",
                        "entry_id": "entry-1",
                        "text": "Q3 liquidity increased",
                        "src": {
                            "stable_id": "doc-1",
                            "page": 3,
                            "quote": "Increased liquidity",
                            "method": "parser",
                        },
                    },
                ],
            }
        ],
        "themes": [
            {
                "id": "theme-a",
                "name": "Liquidity Buffer",
                "periods": ["2025Q1"],
            }
        ],
        "documents": [{"name": "doc-1", "date": "2025-01-01"}],
        "gaps": [
            {
                "q": "2025Q2",
                "detail": "Q2 letter delayed pending audit",
                "note": "Follow up scheduled with IR",
                "tags": ["audit", "ir"],
            },
            {
                "category": "benchmark",
                "note": "Peer index unavailable",
            },
        ],
    }
    shape2_path = tmp_path / "shape2.json"
    shape2_path.write_text(json.dumps(shape2), encoding="utf-8")
    assert validate_store(shape2_path).valid

    for view in ("list", "grid"):
        out_path = tmp_path / f"shape2_{view}.html"
        assert (
            html_main(
                [
                    "--store",
                    str(shape2_path),
                    "--document-paths",
                    str(PATHS),
                    "--title",
                    "Custom Hub Title",
                    "--view",
                    view,
                    "--out",
                    str(out_path),
                ]
            )
            == 0
        )
        raw_html = out_path.read_text(encoding="utf-8")
        assert "<h1>Custom Hub Title</h1>" in raw_html
        parsed = _HubParser(raw_html)
        fund_text = " ".join(parsed.section_text["fund-info"])
        assert "Summit Credit Partners" in fund_text
        assert "Summit Capital Management" in fund_text

        themes_text = " ".join(parsed.section_text["themes-table"])
        assert "Liquidity Buffer" in themes_text
        assert "2025Q1" in themes_text

        gaps_text = " ".join(parsed.section_text["gaps-table"])
        assert "2025Q2" in gaps_text
        assert "Q2 letter delayed pending audit" in gaps_text
        assert "Follow up scheduled with IR" in gaps_text
        assert "audit, ir" in gaps_text
        assert "benchmark" in gaps_text
        assert "Peer index unavailable" in gaps_text

        if view == "grid":
            assert parsed.table_headers["section-grid"] == [
                "Section",
                "2025Q1",
                "2025Q2",
                "2025Q3",
            ]


def test_adapt_store_metadata_variants_and_errors(tmp_path: Path) -> None:
    paths = json.loads(PATHS.read_text(encoding="utf-8"))
    base = json.loads(STORE.read_text(encoding="utf-8"))

    # Empty fund dict, unsorted periods without sort key, themes with description/nulls, varied gaps.
    variant = deepcopy(base)
    variant["fund"] = {}
    variant["periods"] = [{"id": "2025Q2"}, {"id": "2025Q1"}]
    variant["themes"] = [
        {
            "id": None,
            "name": None,
            "desc": None,
            "description": "Fallback description",
            "custom": {"flag": True},
        },
        {
            "id": "t2",
            "name": "Named Theme",
            "desc": "Primary desc",
            "description": "Secondary desc",
            "periods": ["2025Q1"],
        },
    ]
    variant["gaps"] = [{"period": "2025Q2", "q": "2025Q2", "empty": "", "count": 2}]
    adapted = adapt_store(variant, paths)
    assert adapted.fund is None
    assert adapted.periods == ("2025Q2", "2025Q1")
    assert len(adapted.themes) == 2
    assert adapted.themes[0].description == "Fallback description"
    assert adapted.themes[0].extra == {"custom": {"flag": True}}
    assert adapted.themes[1].description == "Primary desc"
    assert adapted.themes[1].extra == {"description": "Secondary desc"}
    assert adapted.gaps[0].period == "2025Q2"

    # CLI falls back to default title when fund has no name.
    no_fund_path = tmp_path / "no_fund.json"
    no_fund_path.write_text(json.dumps(variant), encoding="utf-8")
    out_html = tmp_path / "no_fund.html"
    assert (
        html_main(
            ["--store", str(no_fund_path), "--document-paths", str(PATHS), "--out", str(out_html)]
        )
        == 0
    )
    assert "<h1>Evidence hub</h1>" in out_html.read_text(encoding="utf-8")

    # Malformed metadata structures raise CommunicationRenderError.
    bad_cases: list[tuple[str, object, str]] = [
        ("fund", "not-a-dict", "fund must be an object"),
        ("periods", "not-a-list", "periods must be an array"),
        ("periods", ["not-an-object"], r"periods\[0\] must be an object"),
        ("periods", [{"id": "2025Q1"}, {"id": "2025Q1"}], "duplicate period ID"),
        ("themes", "not-a-list", "themes must be an array"),
        ("themes", ["not-an-object"], r"themes\[0\] must be an object"),
        ("themes", [{"periods": "2025Q1"}], r"themes\[0\]\.periods must be an array"),
        ("gaps", "not-a-list", "gaps must be an array"),
        ("gaps", ["not-an-object"], r"gaps\[0\] must be an object"),
    ]
    for field_name, bad_value, pattern in bad_cases:
        broken = deepcopy(base)
        broken[field_name] = bad_value
        with pytest.raises(CommunicationRenderError, match=pattern):
            adapt_store(broken, paths)


def test_edited_mention_text_error_names_candidate_new_record_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corrected_store = _corrected_63b_store(tmp_path)
    adapted_corrected = adapt_profile(corrected_store, PATHS)
    new_mention_id = next(
        record.record_id
        for record in adapted_corrected.records
        if record.record_id.startswith("entry-1/mention/")
    )
    assert new_mention_id != CAPITAL_MENTION

    # Editing mention text ($36B -> $63B) and rebuilding with the old manifest exits 2,
    # preserves any existing --out file (even with --force), and names the stale source,
    # candidate new mention record ID, and uncovered record IDs in stderr.
    for existing_output in (False, True):
        for force in (False, True):
            output = tmp_path / f"edited_{existing_output}_{force}.pptx"
            preserved = b"previous reviewed deck bytes"
            if existing_output:
                output.write_bytes(preserved)
            args = [
                "--store",
                str(corrected_store),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(MANIFEST),
                "--template",
                str(TEMPLATE),
                "--out",
                str(output),
            ]
            if force:
                args.append("--force")
            assert pptx_main(args) == 2
            captured = capsys.readouterr()
            assert captured.out == ""
            assert "slide_id 'capital'" in captured.err
            assert f"record:{CAPITAL_MENTION}" in captured.err
            assert (
                f"candidate record IDs: record:{new_mention_id}, "
                "record:entry-1/thesis, record:entry-1/publication" in captured.err
            )
            assert (
                f"uncovered record IDs: record:{new_mention_id}, "
                "record:entry-1/thesis, record:entry-1/publication" in captured.err
            )
            if existing_output:
                assert output.read_bytes() == preserved
            else:
                assert not output.exists()

    # Multi-entry communication store: stale entry-2 mention prioritizes entry-2 uncovered
    # candidates before covered entry-2 records and excludes entry-1 from candidates, while
    # still reporting all uncovered record IDs.
    multi_data = json.loads(STORE.read_text(encoding="utf-8"))
    multi_data["entries"].append(
        {
            "id": "entry-2",
            "name": "Liquidity",
            "first": "2025Q1",
            "last": "2025Q2",
            "thesis": "Cash buffer of $5B",
            "mentions": [
                {
                    "q": "2025Q2",
                    "entry_id": "entry-2",
                    "text": "Cash buffer increased to $5B",
                    "src": {
                        "stable_id": "doc-1",
                        "page": 5,
                        "quote": "Cash buffer of $5B",
                        "method": "parser",
                    },
                }
            ],
        }
    )
    multi_store_path = tmp_path / "multi_entry.json"
    multi_store_path.write_text(json.dumps(multi_data), encoding="utf-8")
    multi_adapted = adapt_profile(multi_store_path, PATHS)
    entry2_mention_id = next(
        record.record_id
        for record in multi_adapted.records
        if record.record_id.startswith("entry-2/mention/")
    )

    multi_manifest_path = tmp_path / "multi_manifest.json"
    multi_manifest_path.write_text(
        json.dumps(
            {
                "slides": [
                    {
                        "slide_id": "liquidity-thesis",
                        "title": "Liquidity Thesis",
                        "layout": "Title and Content",
                        "source": "record:entry-2/thesis",
                    },
                    {
                        "slide_id": "liquidity-mention",
                        "title": "Liquidity Mention",
                        "layout": "Title and Content",
                        "source": "record:entry-2/mention/0000000000000000",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    multi_out = tmp_path / "multi.pptx"
    multi_out.write_bytes(b"existing multi deck")
    assert (
        pptx_main(
            [
                "--store",
                str(multi_store_path),
                "--document-paths",
                str(PATHS),
                "--manifest",
                str(multi_manifest_path),
                "--template",
                str(TEMPLATE),
                "--out",
                str(multi_out),
                "--force",
            ]
        )
        == 2
    )
    multi_err = capsys.readouterr().err
    assert "slide_id 'liquidity-mention'" in multi_err
    assert "record:entry-2/mention/0000000000000000" in multi_err
    assert f"candidate record IDs: record:{entry2_mention_id}, record:entry-2/thesis; " in multi_err
    assert (
        f"uncovered record IDs: record:{CAPITAL_MENTION}, record:entry-1/thesis, "
        f"record:entry-1/publication, record:{entry2_mention_id}" in multi_err
    )
    assert multi_out.read_bytes() == b"existing multi deck"

    # Unknown entry prefix falls back to all uncovered/available record IDs (uncovered first).
    unknown_prefix_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "liquidity-thesis",
                    "title": "Liquidity Thesis",
                    "layout": "Title and Content",
                    "source": "record:entry-2/thesis",
                },
                {
                    "slide_id": "missing-entry",
                    "title": "Missing Entry",
                    "layout": "Title and Content",
                    "source": "record:entry-99/mention/0000000000000000",
                },
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'missing-entry'") as unknown_exc_info:
        build_deck(TEMPLATE, unknown_prefix_manifest, multi_adapted)
    unknown_msg = str(unknown_exc_info.value)
    assert "record:entry-99/mention/0000000000000000" in unknown_msg
    assert (
        f"candidate record IDs: record:{CAPITAL_MENTION}, record:entry-1/thesis, "
        f"record:entry-1/publication, record:{entry2_mention_id}, record:entry-2/thesis; "
        in unknown_msg
    )
    assert (
        f"uncovered record IDs: record:{CAPITAL_MENTION}, record:entry-1/thesis, "
        f"record:entry-1/publication, record:{entry2_mention_id}" in unknown_msg
    )

    # Nonexistent ID with no matching entry prefix on synthetic_store.json falls back to
    # all uncovered/available record IDs (uncovered prioritized before covered).
    from deliverable_render.store import Store

    synthetic_store = Store.from_json(HERE / "fixtures" / "synthetic_store.json")
    synthetic_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "gov",
                    "title": "Governance",
                    "layout": "Title and Content",
                    "source": "record:gov-24",
                },
                {
                    "slide_id": "missing",
                    "title": "Missing",
                    "layout": "Title and Content",
                    "source": "record:nonexistent-id",
                },
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'missing'") as exc_info:
        build_deck(TEMPLATE, synthetic_manifest, synthetic_store)
    synthetic_message = str(exc_info.value)
    assert "record:nonexistent-id" in synthetic_message
    assert "candidate record IDs: record:gov-25, record:risk-25, record:gov-24" in synthetic_message
    assert "uncovered record IDs: record:gov-25, record:risk-25" in synthetic_message

    # Also cover /thesis and /publication prefix extraction when missing.
    pub_missing_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "missing-pub",
                    "title": "Missing Publication",
                    "layout": "Title and Content",
                    "source": "record:entry-2/publication",
                }
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'missing-pub'") as pub_exc_info:
        build_deck(TEMPLATE, pub_missing_manifest, multi_adapted)
    assert f"candidate record IDs: record:{entry2_mention_id}, record:entry-2/thesis; " in str(
        pub_exc_info.value
    )

    no_thesis_data = deepcopy(multi_data)
    no_thesis_data["entries"][1].pop("thesis", None)
    no_thesis_store = adapt_store(no_thesis_data, json.loads(PATHS.read_text(encoding="utf-8")))
    thesis_missing_manifest = DeckManifest.from_mapping(
        {
            "slides": [
                {
                    "slide_id": "missing-thesis",
                    "title": "Missing Thesis",
                    "layout": "Title and Content",
                    "source": "record:entry-2/thesis",
                }
            ]
        }
    )
    with pytest.raises(DeckBuildError, match="slide_id 'missing-thesis'") as thesis_exc_info:
        build_deck(TEMPLATE, thesis_missing_manifest, no_thesis_store)
    assert f"candidate record IDs: record:{entry2_mention_id}; " in str(thesis_exc_info.value)


@dataclass
class _InstrumentedStore:
    path: Path
    initial_bytes: bytes
    initial_sha256: str
    replacement_bytes: bytes | None
    replacement_sha256: str | None
    read_count: int = 0


@pytest.fixture
def instrumented_store_factory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., _InstrumentedStore]:
    """Create a temporary store whose content reads are counted and optionally swapped after read 1."""
    original_open = Path.open
    tracked: dict[Path, _InstrumentedStore] = {}

    def _tracked_open(self: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        handle = original_open(self, mode, *args, **kwargs)
        entry = tracked.get(self.resolve())
        if entry is not None and "r" in mode and not any(flag in mode for flag in ("w", "a", "x")):
            entry.read_count += 1
            if entry.read_count == 1 and entry.replacement_bytes is not None:
                staged = entry.path.parent / f".swap-{entry.path.name}"
                with original_open(staged, "wb") as stream:
                    stream.write(entry.replacement_bytes)
                os.replace(staged, entry.path)
        return handle

    monkeypatch.setattr(Path, "open", _tracked_open)

    def _make(
        name: str,
        initial_bytes: bytes,
        *,
        replacement_bytes: bytes | None = None,
    ) -> _InstrumentedStore:
        path = tmp_path / name
        with original_open(path, "wb") as stream:
            stream.write(initial_bytes)
        entry = _InstrumentedStore(
            path=path,
            initial_bytes=initial_bytes,
            initial_sha256=hashlib.sha256(initial_bytes).hexdigest(),
            replacement_bytes=replacement_bytes,
            replacement_sha256=(
                hashlib.sha256(replacement_bytes).hexdigest()
                if replacement_bytes is not None
                else None
            ),
        )
        tracked[path.resolve()] = entry
        return entry

    return _make


def _snapshot_store_bytes(fund_name: str, *, amount: str = "$36B") -> bytes:
    data = json.loads(STORE.read_text(encoding="utf-8"))
    data["fund"]["name"] = fund_name
    entry = data["entries"][0]
    entry["thesis"] = f"Assets of {amount}"
    entry["mentions"][0]["text"] = f"Capital of {amount}"
    entry["mentions"][0]["src"]["quote"] = f"Assets of {amount}"
    return json.dumps(data).encode("utf-8")


def test_docx_memo_reads_store_once_for_validation_pin_and_rendering(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    instrumented_store_factory: Callable[..., _InstrumentedStore],
) -> None:
    """DOCX communication-synthesis memo must validate, hash, and render from one store read."""
    snapshot_one_bytes = _snapshot_store_bytes("Snapshot One Fund", amount="$36B")
    snapshot_two_bytes = _snapshot_store_bytes("Snapshot Two Fund", amount="$63B")

    # 1. Overlay pinned to snapshot 1 succeeds in ordinary and strict modes (change + continuity)
    #    even when snapshot 2 atomically replaces the file immediately after the first read.
    for strict in (False, True):
        for kind in ("change", "continuity"):
            inst = instrumented_store_factory(
                f"store_match_{strict}_{kind}.json",
                snapshot_one_bytes,
                replacement_bytes=snapshot_two_bytes,
            )
            overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
            overlay_data["store_sha256"] = inst.initial_sha256
            overlay_path = tmp_path / f"overlay_match_{strict}_{kind}.json"
            overlay_path.write_text(json.dumps(overlay_data), encoding="utf-8")

            out = tmp_path / f"memo_match_{strict}_{kind}.docx"
            extra = ["--kind", kind]
            if strict:
                extra.append("--strict")
            assert docx_main(_docx_comm_args(inst.path, overlay_path, out, *extra)) == 0
            assert capsys.readouterr().err == ""
            assert inst.read_count == 1
            text = " ".join(p.text for p in Document(str(out)).paragraphs)
            assert "Snapshot One Fund" in text
            assert "Snapshot Two Fund" not in text
            if kind == "change":
                assert "Assets of $36B" in text
                assert "$63B" not in text
            else:
                assert "Policy unchanged" in text
            # Confirm the atomic swap to snapshot 2 actually occurred on disk after read 1.
            assert inst.path.read_bytes() == snapshot_two_bytes

    # 2. Overlay pinned to snapshot 2 (post-swap bytes) must fail against snapshot 1 rather than
    #    pinning snapshot 2 while rendering snapshot 1's fields.
    for strict in (False, True):
        for existing_output in (False, True):
            inst = instrumented_store_factory(
                f"store_post_swap_pin_{strict}_{existing_output}.json",
                snapshot_one_bytes,
                replacement_bytes=snapshot_two_bytes,
            )
            assert inst.replacement_sha256 is not None
            overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
            overlay_data["store_sha256"] = inst.replacement_sha256
            overlay_path = tmp_path / f"overlay_post_swap_{strict}_{existing_output}.json"
            overlay_path.write_text(json.dumps(overlay_data), encoding="utf-8")

            out = tmp_path / f"memo_post_swap_{strict}_{existing_output}.docx"
            preserved = b"preserved memo before mismatch"
            if existing_output:
                out.write_bytes(preserved)
            extra = ["--force"]
            if strict:
                extra.append("--strict")
            assert docx_main(_docx_comm_args(inst.path, overlay_path, out, *extra)) == 2
            err = capsys.readouterr().err
            assert inst.read_count == 1
            assert "store_sha256" in err
            assert "does not match store digest" in err
            assert inst.initial_sha256 in err
            assert out.read_bytes() == preserved if existing_output else not out.exists()

    # 3. Validation uses the same single snapshot: valid snapshot 1 succeeds even if swapped to
    #    invalid bytes; invalid snapshot 1 fails even if swapped to valid snapshot 2.
    invalid_bytes = _snapshot_store_bytes("Corrupted Fund", amount="$B")
    valid_then_invalid = instrumented_store_factory(
        "store_valid_then_invalid.json",
        snapshot_one_bytes,
        replacement_bytes=invalid_bytes,
    )
    valid_overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    valid_overlay["store_sha256"] = valid_then_invalid.initial_sha256
    valid_overlay_path = tmp_path / "overlay_valid_then_invalid.json"
    valid_overlay_path.write_text(json.dumps(valid_overlay), encoding="utf-8")
    valid_out = tmp_path / "valid_then_invalid.docx"
    assert (
        docx_main(
            _docx_comm_args(valid_then_invalid.path, valid_overlay_path, valid_out, "--strict")
        )
        == 0
    )
    assert capsys.readouterr().err == ""
    assert valid_then_invalid.read_count == 1
    assert "Snapshot One Fund" in " ".join(p.text for p in Document(str(valid_out)).paragraphs)

    invalid_then_valid = instrumented_store_factory(
        "store_invalid_then_valid.json",
        invalid_bytes,
        replacement_bytes=snapshot_two_bytes,
    )
    invalid_overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    invalid_overlay["store_sha256"] = invalid_then_valid.replacement_sha256
    invalid_overlay_path = tmp_path / "overlay_invalid_then_valid.json"
    invalid_overlay_path.write_text(json.dumps(invalid_overlay), encoding="utf-8")
    invalid_out = tmp_path / "invalid_then_valid.docx"
    assert (
        docx_main(_docx_comm_args(invalid_then_valid.path, invalid_overlay_path, invalid_out)) == 2
    )
    assert "store validation:" in capsys.readouterr().err
    assert invalid_then_valid.read_count == 1
    assert not invalid_out.exists()

    # 4. Document-path validation still enforces --document-root and declared document mappings
    #    against the parsed snapshot with a single store read.
    doc_root = tmp_path / "doc-root"
    doc_root.mkdir()
    rel_paths = tmp_path / "rel_paths.json"
    rel_paths.write_text(json.dumps({"doc-1": "letters/q2.pdf"}), encoding="utf-8")
    inst_rel = instrumented_store_factory(
        "store_rel_docroot.json",
        snapshot_one_bytes,
        replacement_bytes=snapshot_two_bytes,
    )
    rel_overlay = json.loads(MEMO.read_text(encoding="utf-8"))
    rel_overlay["store_sha256"] = inst_rel.initial_sha256
    rel_overlay_path = tmp_path / "rel_overlay.json"
    rel_overlay_path.write_text(json.dumps(rel_overlay), encoding="utf-8")
    rel_out = tmp_path / "rel_ok.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(inst_rel.path),
                "--document-paths",
                str(rel_paths),
                "--document-root",
                str(doc_root),
                "--memo-overlay",
                str(rel_overlay_path),
                "--out",
                str(rel_out),
                "--strict",
            ]
        )
        == 0
    )
    assert capsys.readouterr().err == ""
    assert inst_rel.read_count == 1
    assert "Snapshot One Fund" in " ".join(p.text for p in Document(str(rel_out)).paragraphs)

    escape_paths = tmp_path / "escape_paths.json"
    escape_paths.write_text(json.dumps({"doc-1": "../outside.pdf"}), encoding="utf-8")
    inst_escape = instrumented_store_factory(
        "store_escape_docroot.json",
        snapshot_one_bytes,
        replacement_bytes=snapshot_two_bytes,
    )
    escape_out = tmp_path / "escape_out.docx"
    assert (
        docx_main(
            [
                "--profile",
                "communication-synthesis",
                "--store",
                str(inst_escape.path),
                "--document-paths",
                str(escape_paths),
                "--document-root",
                str(doc_root),
                "--memo-overlay",
                str(rel_overlay_path),
                "--out",
                str(escape_out),
            ]
        )
        == 2
    )
    assert "resolves outside document root" in capsys.readouterr().err
    assert inst_escape.read_count == 1
    assert not escape_out.exists()

    # Missing store file fails cleanly through load_profile as well.
    with pytest.raises(CommunicationRenderError, match="cannot read JSON store"):
        load_profile(tmp_path / "nonexistent-store.json", PATHS)


@pytest.mark.parametrize("strict", [False, True], ids=["ordinary", "strict"])
def test_docx_memo_overlay_variants_in_ordinary_and_strict_modes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    strict: bool,
) -> None:
    """Matching, stale, and unpinned overlay fixtures keep their outcomes in ordinary and strict modes."""
    corrected_store = _corrected_63b_store(tmp_path)
    original_sha256 = hashlib.sha256(STORE.read_bytes()).hexdigest()
    mode_flag = ("--strict",) if strict else ()

    # Matching overlay pinned by store_sha256 succeeds cleanly in both modes.
    sha_overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
    sha_overlay_data["store_sha256"] = original_sha256
    sha_overlay = tmp_path / f"sha_overlay_{strict}.json"
    sha_overlay.write_text(json.dumps(sha_overlay_data), encoding="utf-8")

    sha_match_out = tmp_path / f"sha_match_{strict}.docx"
    assert docx_main(_docx_comm_args(STORE, sha_overlay, sha_match_out, *mode_flag)) == 0
    assert capsys.readouterr().err == ""
    assert "Assets of $36B" in " ".join(p.text for p in Document(str(sha_match_out)).paragraphs)

    # Matching overlay pinned by record_ids succeeds cleanly in both modes.
    rec_overlay_data = json.loads(MEMO.read_text(encoding="utf-8"))
    rec_overlay_data["changes"][0]["record_ids"] = [f"record:{CAPITAL_MENTION}"]
    rec_overlay_data["continuity"] = []
    rec_overlay = tmp_path / f"rec_overlay_{strict}.json"
    rec_overlay.write_text(json.dumps(rec_overlay_data), encoding="utf-8")

    rec_match_out = tmp_path / f"rec_match_{strict}.docx"
    assert docx_main(_docx_comm_args(STORE, rec_overlay, rec_match_out, *mode_flag)) == 0
    assert capsys.readouterr().err == ""
    assert "Assets of $36B" in " ".join(p.text for p in Document(str(rec_match_out)).paragraphs)

    # Stale store_sha256 overlay fails before publishing in both ordinary and strict modes.
    for existing_output in (False, True):
        out = tmp_path / f"sha_stale_{strict}_{existing_output}.docx"
        preserved = b"preserved before stale sha"
        if existing_output:
            out.write_bytes(preserved)
        assert (
            docx_main(_docx_comm_args(corrected_store, sha_overlay, out, *mode_flag, "--force"))
            == 2
        )
        err = capsys.readouterr().err
        assert "store_sha256" in err
        assert "does not match store digest" in err
        assert out.read_bytes() == preserved if existing_output else not out.exists()

    # Stale record_ids overlay fails before publishing in both ordinary and strict modes.
    for existing_output in (False, True):
        out = tmp_path / f"rec_stale_{strict}_{existing_output}.docx"
        preserved = b"preserved before stale record_id"
        if existing_output:
            out.write_bytes(preserved)
        assert (
            docx_main(_docx_comm_args(corrected_store, rec_overlay, out, *mode_flag, "--force"))
            == 2
        )
        err = capsys.readouterr().err
        assert CAPITAL_MENTION in err
        assert "absent from render store" in err
        assert out.read_bytes() == preserved if existing_output else not out.exists()

    # Unpinned overlay against matching store warns and publishes in ordinary mode,
    # and fails without publishing in strict mode.
    unpinned_matching_out = tmp_path / f"unpinned_matching_{strict}.docx"
    preserved_unpinned = b"preserved before strict unpinned"
    if strict:
        unpinned_matching_out.write_bytes(preserved_unpinned)
    rc_unpinned_match = docx_main(
        _docx_comm_args(
            STORE, MEMO, unpinned_matching_out, *mode_flag, *(() if not strict else ("--force",))
        )
    )
    err_unpinned_match = capsys.readouterr().err
    assert "render-docx-memo: warning:" in err_unpinned_match
    assert "unpinned" in err_unpinned_match
    if strict:
        assert rc_unpinned_match == 2
        assert "strict mode rejects" in err_unpinned_match
        assert unpinned_matching_out.read_bytes() == preserved_unpinned
    else:
        assert rc_unpinned_match == 0
        assert "Assets of $36B" in " ".join(
            p.text for p in Document(str(unpinned_matching_out)).paragraphs
        )

    # Unpinned overlay against corrected $63B store warns on unpinned + figure divergence and
    # publishes in ordinary mode, and fails without publishing in strict mode.
    unpinned_stale_out = tmp_path / f"unpinned_stale_{strict}.docx"
    if strict:
        unpinned_stale_out.write_bytes(preserved_unpinned)
    rc_unpinned_stale = docx_main(
        _docx_comm_args(
            corrected_store,
            MEMO,
            unpinned_stale_out,
            *mode_flag,
            *(() if not strict else ("--force",)),
        )
    )
    err_unpinned_stale = capsys.readouterr().err
    assert "render-docx-memo: warning:" in err_unpinned_stale
    assert "unpinned" in err_unpinned_stale
    assert "$36B" in err_unpinned_stale
    assert "$63B" in err_unpinned_stale
    if strict:
        assert rc_unpinned_stale == 2
        assert "strict mode rejects" in err_unpinned_stale
        assert unpinned_stale_out.read_bytes() == preserved_unpinned
    else:
        assert rc_unpinned_stale == 0
        assert unpinned_stale_out.is_file()
