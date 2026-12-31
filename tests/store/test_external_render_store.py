"""External versioned render stores with upstream fact_ref and relative document paths."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import urllib.parse
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from pptx import Presentation

from deliverable_render.cli.render_docx import main as docx_main
from deliverable_render.cli.render_html import main as html_main
from deliverable_render.cli.render_pptx import main as pptx_main
from deliverable_render.store.validate import validate_store

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
DECK_TEMPLATE = FIXTURES / "deck" / "synthetic_template.pptx"
EXTERNAL_DECK_MANIFEST = {
    "slides": [
        {
            "slide_id": "thesis",
            "title": "Management fee rate",
            "layout": "Title and Content",
            "source": "record:fees.management_fee_rate/thesis",
        }
    ]
}
EXTERNAL_MEMO_OVERLAY = {
    "period_prior": "2024-06-30",
    "period_current": "2026-03-04",
    "changes": [
        {
            "canonical_section": "Fees",
            "change_type": "Change",
            "tier": "T1",
            "prior_text": "Prior fee language",
            "current_text": "Current fee language",
        }
    ],
}


class _LinkCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name == "href" and value is not None:
                self.hrefs.append(value)


@dataclass(frozen=True)
class _ExternalStoreBundle:
    store_path: Path
    paths_path: Path
    store_data: dict[str, Any]
    sha_a: str
    sha_b: str


def _write_external_store(tmp_path: Path) -> _ExternalStoreBundle:
    source_dir = tmp_path / "source"
    source_dir.mkdir(parents=True, exist_ok=True)

    bytes_a = b"%PDF-1.4\n% synthetic_lpa\n"
    bytes_b = b"%PDF-1.4\n% summit_arc_investment_update\n"
    sha_a = hashlib.sha256(bytes_a).hexdigest()
    sha_b = hashlib.sha256(bytes_b).hexdigest()

    (source_dir / f"{sha_a}.pdf").write_bytes(bytes_a)
    (source_dir / f"{sha_b}.pdf").write_bytes(bytes_b)

    fact_1 = "var:" + hashlib.sha256(b"fact-1").hexdigest()
    fact_2 = "var:" + hashlib.sha256(b"fact-2").hexdigest()
    fact_3 = "var:" + hashlib.sha256(b"fact-3").hexdigest()

    store_data: dict[str, Any] = {
        "schema_version": "render-store/v1",
        "fund": {
            "name": "fund:summit_arc_special_situations",
            "entity_ref": "fund:summit_arc_special_situations",
        },
        "periods": [
            {"id": "2024-06-30", "sort": 1, "label": "2024-06-30", "kind": "as_of"},
            {"id": "2026-03-04", "sort": 2, "label": "2026-03-04", "kind": "as_of"},
        ],
        "entries": [
            {
                "id": "fees.management_fee_rate",
                "name": "Management fee rate",
                "first": "2024-06-30",
                "last": "2026-03-04",
                "thesis": (
                    "Sources differ. stranske/Doc-Lineage (2024-06-30): "
                    "1.75% a year, then 1.25% a year. "
                    "stranske/Inv-Man-Intake (2026-03-04): 1.25% a year."
                ),
                "mentions": [
                    {
                        "q": "2024-06-30",
                        "entry_id": "fees.management_fee_rate",
                        "text": "1.75% a year (Commitment Period), stated by stranske/Doc-Lineage",
                        "value": 0.0175,
                        "unit": "ratio_per_year",
                        "producer": "stranske/Doc-Lineage",
                        "step": 0,
                        "src": {
                            "schema_version": "evidence-object/v1",
                            "evidence_id": "ev-a-0",
                            "fact_ref": fact_1,
                            "source_id": sha_a,
                            "method": "text",
                            "excerpt": "an annual management fee equal to 1.75%",
                            "locator": {"page": 0},
                        },
                    },
                    {
                        "q": "2024-06-30",
                        "entry_id": "fees.management_fee_rate",
                        "text": "1.25% a year (thereafter), stated by stranske/Doc-Lineage",
                        "value": 0.0125,
                        "unit": "ratio_per_year",
                        "producer": "stranske/Doc-Lineage",
                        "step": 1,
                        "src": {
                            "schema_version": "evidence-object/v1",
                            "evidence_id": "ev-a-1",
                            "fact_ref": fact_2,
                            "source_id": sha_a,
                            "method": "text",
                            "excerpt": "and 1.25% of invested capital thereafter",
                            "locator": {"page": 0},
                        },
                    },
                    {
                        "q": "2026-03-04",
                        "entry_id": "fees.management_fee_rate",
                        "text": "1.25% a year, stated by stranske/Inv-Man-Intake",
                        "value": 0.0125,
                        "unit": "ratio_per_year",
                        "producer": "stranske/Inv-Man-Intake",
                        "src": {
                            "schema_version": "evidence-object/v1",
                            "evidence_id": "ev-b-0",
                            "fact_ref": fact_3,
                            "source_id": sha_b,
                            "method": "text",
                            "excerpt": "Management Fee: 1.25%",
                            "locator": {"page": 2},
                        },
                    },
                ],
            }
        ],
        "themes": [],
        "documents": [
            {"stable_id": sha_a, "name": "synthetic_lpa.pdf"},
            {"stable_id": sha_b, "name": "summit_arc_investment_update.pdf"},
        ],
        "gaps": [],
    }

    store_path = tmp_path / "store.json"
    store_path.write_text(json.dumps(store_data, indent=2), encoding="utf-8")

    document_paths = {
        sha_a: f"source/{sha_a}.pdf",
        sha_b: f"source/{sha_b}.pdf",
    }
    paths_path = tmp_path / "document-paths.json"
    paths_path.write_text(json.dumps(document_paths, indent=2), encoding="utf-8")

    return _ExternalStoreBundle(
        store_path=store_path,
        paths_path=paths_path,
        store_data=store_data,
        sha_a=sha_a,
        sha_b=sha_b,
    )


def test_versioned_store_validates_with_upstream_fact_ref(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    mentions = bundle.store_data["entries"][0]["mentions"]
    assert len(mentions) == 3
    for mention in mentions:
        assert re.fullmatch(r"var:[0-9a-f]{64}", mention["src"]["fact_ref"])

    report = validate_store(bundle.store_path)
    assert report.issues == []
    assert report.valid


def _document_ref(sha256: str, *, page: int) -> dict[str, Any]:
    return {
        "sha256": sha256,
        "doc_key": "manager:test/manager_letter/2026-10-01",
        "doc_type": "manager_letter",
        "page": page,
        "text_basis": "native",
    }


def test_versioned_store_accepts_matching_document_ref_sha256(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    mentions = bundle.store_data["entries"][0]["mentions"]
    mentions[0]["src"]["document_ref"] = _document_ref(bundle.sha_a, page=0)
    mentions[2]["src"]["document_ref"] = _document_ref(bundle.sha_b, page=2)
    bundle.store_path.write_text(json.dumps(bundle.store_data, indent=2), encoding="utf-8")

    report = validate_store(bundle.store_path)
    assert report.valid, report.issues

    exit_code = html_main(
        [
            "--store",
            str(bundle.store_path),
            "--document-paths",
            str(bundle.paths_path),
            "--document-root",
            str(tmp_path),
            "--out",
            str(tmp_path / "hub.html"),
        ]
    )
    assert exit_code == 0


def test_versioned_store_rejects_conflicting_document_ref_sha256(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    mention = bundle.store_data["entries"][0]["mentions"][0]
    other_sha = bundle.sha_b
    mention["src"]["document_ref"] = _document_ref(other_sha, page=0)
    bundle.store_path.write_text(json.dumps(bundle.store_data, indent=2), encoding="utf-8")
    original_bytes = bundle.store_path.read_bytes()

    report = validate_store(bundle.store_path)
    assert not report.valid
    assert len(report.issues) == 1
    issue = report.issues[0]
    assert issue.code == "evidence-digest-conflict"
    assert issue.path == "/entries/0/mentions/0/src/document_ref/sha256"
    assert bundle.sha_a in issue.message
    assert other_sha in issue.message

    output_path = tmp_path / "blocked.html"
    output_path.write_bytes(b"prior output must remain")
    exit_code = html_main(
        [
            "--store",
            str(bundle.store_path),
            "--document-paths",
            str(bundle.paths_path),
            "--document-root",
            str(tmp_path),
            "--out",
            str(output_path),
            "--force",
        ]
    )
    assert exit_code == 2
    assert output_path.read_bytes() == b"prior output must remain"
    assert bundle.store_path.read_bytes() == original_bytes


def test_versioned_store_renders_both_source_page_links(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    output_path = tmp_path / "hub.html"

    exit_code = html_main(
        [
            "--store",
            str(bundle.store_path),
            "--document-paths",
            str(bundle.paths_path),
            "--document-root",
            str(tmp_path),
            "--out",
            str(output_path),
        ]
    )
    assert exit_code == 0

    html = output_path.read_text(encoding="utf-8")
    collector = _LinkCollector()
    collector.feed(html)

    expected_a = f"{(tmp_path / 'source' / f'{bundle.sha_a}.pdf').resolve().as_uri()}#page=1"
    expected_b = f"{(tmp_path / 'source' / f'{bundle.sha_b}.pdf').resolve().as_uri()}#page=3"
    assert expected_a in collector.hrefs
    assert expected_b in collector.hrefs
    assert "1.75% a year (Commitment Period), stated by stranske/Doc-Lineage" in html
    assert "1.25% a year (thereafter), stated by stranske/Doc-Lineage" in html
    assert "1.25% a year, stated by stranske/Inv-Man-Intake" in html


def test_unversioned_store_still_refuses_foreign_fact_ref(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    unversioned = dict(bundle.store_data)
    del unversioned["schema_version"]
    bundle.store_path.write_text(json.dumps(unversioned, indent=2), encoding="utf-8")

    report = validate_store(bundle.store_path)
    assert not report.valid
    assert any(
        "fact_ref does not match the enclosing store location" in issue.message
        for issue in report.issues
    )


def test_unknown_schema_version_is_refused(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    unknown = dict(bundle.store_data)
    unknown["schema_version"] = "render-store/v9"
    bundle.store_path.write_text(json.dumps(unknown, indent=2), encoding="utf-8")

    report = validate_store(bundle.store_path)
    assert not report.valid
    assert len(report.issues) == 1
    assert report.issues[0].code == "schema-version"
    assert report.issues[0].path == "/schema_version"


def _office_relative_path_args(
    bundle: _ExternalStoreBundle,
    tmp_path: Path,
    *,
    document_root: str | None,
    deck_out: Path,
    memo_out: Path,
    paths_path: Path | None = None,
) -> tuple[list[str], list[str]]:
    paths = paths_path or bundle.paths_path
    common = [
        "--store",
        str(bundle.store_path),
        "--document-paths",
        str(paths),
    ]
    if document_root is not None:
        common.extend(["--document-root", document_root])
    manifest_path = tmp_path / "deck-manifest.json"
    manifest_path.write_text(json.dumps(EXTERNAL_DECK_MANIFEST), encoding="utf-8")
    memo_path = tmp_path / "memo-overlay.json"
    memo_path.write_text(json.dumps(EXTERNAL_MEMO_OVERLAY), encoding="utf-8")
    pptx_args = [
        *common,
        "--manifest",
        str(manifest_path),
        "--template",
        str(DECK_TEMPLATE),
        "--out",
        str(deck_out),
    ]
    docx_args = [
        *common,
        "--profile",
        "communication-synthesis",
        "--memo-overlay",
        str(memo_path),
        "--out",
        str(memo_out),
    ]
    return pptx_args, docx_args


def test_relative_path_needs_document_root(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)

    out_without_root = tmp_path / "hub-no-root.html"
    deck_without_root = tmp_path / "deck-no-root.pptx"
    memo_without_root = tmp_path / "memo-no-root.docx"
    pptx_args, docx_args = _office_relative_path_args(
        bundle,
        tmp_path,
        document_root=None,
        deck_out=deck_without_root,
        memo_out=memo_without_root,
    )
    assert (
        html_main(
            [
                "--store",
                str(bundle.store_path),
                "--document-paths",
                str(bundle.paths_path),
                "--out",
                str(out_without_root),
            ]
        )
        == 2
    )
    assert not out_without_root.exists()
    assert pptx_main(pptx_args) == 2
    assert not deck_without_root.exists()
    assert docx_main(docx_args) == 2
    assert not memo_without_root.exists()

    escaping_paths = tmp_path / "escaping-paths.json"
    escaping_paths.write_text(
        json.dumps(
            {
                bundle.sha_a: "../outside.pdf",
                bundle.sha_b: f"source/{bundle.sha_b}.pdf",
            }
        ),
        encoding="utf-8",
    )
    out_escaping = tmp_path / "hub-escaping.html"
    deck_escaping = tmp_path / "deck-escaping.pptx"
    memo_escaping = tmp_path / "memo-escaping.docx"
    pptx_args, docx_args = _office_relative_path_args(
        bundle,
        tmp_path,
        document_root=str(tmp_path),
        deck_out=deck_escaping,
        memo_out=memo_escaping,
        paths_path=escaping_paths,
    )
    assert (
        html_main(
            [
                "--store",
                str(bundle.store_path),
                "--document-paths",
                str(escaping_paths),
                "--document-root",
                str(tmp_path),
                "--out",
                str(out_escaping),
            ]
        )
        == 2
    )
    assert not out_escaping.exists()
    assert pptx_main(pptx_args) == 2
    assert not deck_escaping.exists()
    assert docx_main(docx_args) == 2
    assert not memo_escaping.exists()


def test_versioned_store_renders_deck_and_memo_with_document_root(tmp_path: Path) -> None:
    bundle = _write_external_store(tmp_path)
    source_a = tmp_path / "source" / f"{bundle.sha_a}.pdf"
    source_b = tmp_path / "source" / f"{bundle.sha_b}.pdf"
    digests = {source_a: hashlib.sha256(source_a.read_bytes()).hexdigest()}

    deck_out = tmp_path / "deck.pptx"
    memo_out = tmp_path / "memo.docx"
    pptx_args, docx_args = _office_relative_path_args(
        bundle,
        tmp_path,
        document_root=str(tmp_path),
        deck_out=deck_out,
        memo_out=memo_out,
    )
    assert pptx_main(pptx_args) == 0
    assert len(Presentation(deck_out).slides) == 1
    assert docx_main(docx_args) == 0
    assert memo_out.is_file()

    for path, digest in digests.items():
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    assert hashlib.sha256(source_b.read_bytes()).hexdigest() == bundle.sha_b


MOSAIC_FIXTURE = FIXTURES / "upstream" / "mosaic-output"


def test_relative_link_mode_requires_document_root(tmp_path: Path) -> None:
    output_path = tmp_path / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(MOSAIC_FIXTURE / "render-store.json"),
                "--document-paths",
                str(MOSAIC_FIXTURE / "document-paths.json"),
                "--link-mode",
                "relative",
                "--out",
                str(output_path),
            ]
        )
        == 2
    )
    assert not output_path.exists()


def test_relative_link_mode_survives_folder_move(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "mosaic-bundle"
    shutil.copytree(MOSAIC_FIXTURE, bundle_dir)
    hub_path = bundle_dir / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(bundle_dir / "render-store.json"),
                "--document-paths",
                str(bundle_dir / "document-paths.json"),
                "--document-root",
                str(bundle_dir),
                "--link-mode",
                "relative",
                "--out",
                str(hub_path),
            ]
        )
        == 0
    )

    moved_dir = tmp_path / "relocated"
    shutil.move(str(bundle_dir), str(moved_dir))
    hub_path = moved_dir / "hub.html"
    html = hub_path.read_text(encoding="utf-8")
    collector = _LinkCollector()
    collector.feed(html)
    assert collector.hrefs

    for href in collector.hrefs:
        assert not href.startswith("file:")
        path_part, sep, fragment = href.partition("#")
        assert sep and fragment.startswith("page=")
        target = (hub_path.parent / urllib.parse.unquote(path_part)).resolve()
        assert target.is_file(), href


def test_relative_link_mode_refuses_out_of_tree_source(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle_dir = tmp_path / "bundle"
    shutil.copytree(MOSAIC_FIXTURE, bundle_dir)
    paths: dict[str, str] = json.loads(
        (bundle_dir / "document-paths.json").read_text(encoding="utf-8")
    )
    source_id, rel_path = next(iter(paths.items()))
    outside = tmp_path / "outside.pdf"
    shutil.copy(bundle_dir / rel_path, outside)
    paths[source_id] = str(outside.resolve())
    (bundle_dir / "document-paths-local.json").write_text(json.dumps(paths), encoding="utf-8")
    hub_path = bundle_dir / "hub.html"
    assert (
        html_main(
            [
                "--store",
                str(bundle_dir / "render-store.json"),
                "--document-paths",
                str(bundle_dir / "document-paths-local.json"),
                "--document-root",
                str(bundle_dir),
                "--link-mode",
                "relative",
                "--out",
                str(hub_path),
            ]
        )
        == 2
    )
    assert not hub_path.exists()
    assert source_id in capsys.readouterr().err


def test_default_link_mode_output_unchanged_for_mosaic_fixture(tmp_path: Path) -> None:
    implicit_out = tmp_path / "implicit.html"
    explicit_out = tmp_path / "explicit.html"
    common = [
        "--store",
        str(MOSAIC_FIXTURE / "render-store.json"),
        "--document-paths",
        str(MOSAIC_FIXTURE / "document-paths.json"),
        "--document-root",
        str(MOSAIC_FIXTURE),
    ]
    assert html_main([*common, "--out", str(implicit_out)]) == 0
    assert html_main([*common, "--link-mode", "absolute", "--out", str(explicit_out)]) == 0
    assert implicit_out.read_bytes() == explicit_out.read_bytes()
    assert b"file://" in implicit_out.read_bytes()


def _relative_mode_args(bundle_dir: Path, hub_path: Path, *extra: str) -> list[str]:
    return [
        "--store",
        str(bundle_dir / "render-store.json"),
        "--document-paths",
        str(bundle_dir / "document-paths.json"),
        "--document-root",
        str(bundle_dir),
        "--link-mode",
        "relative",
        "--out",
        str(hub_path),
        *extra,
    ]


def _resolved_link_targets(hub_path: Path) -> list[Path]:
    """Resolve each href against the hub's own URL, as a browser does."""
    collector = _LinkCollector()
    collector.feed(hub_path.read_text(encoding="utf-8"))
    assert collector.hrefs
    base = f"{hub_path.parent.resolve().as_uri()}/{hub_path.name}"
    targets = []
    for href in collector.hrefs:
        resolved = urllib.parse.urlsplit(urllib.parse.urljoin(base, href))
        assert resolved.scheme == "file", href
        targets.append(Path(urllib.parse.unquote(resolved.path)))
    return targets


def test_relative_link_mode_strict_checks_sources_from_any_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    bundle_dir = tmp_path / "bundle"
    shutil.copytree(MOSAIC_FIXTURE, bundle_dir)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    hub_path = bundle_dir / "hub.html"

    assert html_main(_relative_mode_args(bundle_dir, hub_path, "--strict")) == 0
    assert hub_path.is_file()
    assert "missing cited source" not in capsys.readouterr().err


def test_relative_link_mode_links_filename_containing_colon(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    shutil.copytree(MOSAIC_FIXTURE, bundle_dir)
    paths_path = bundle_dir / "document-paths.json"
    paths: dict[str, str] = json.loads(paths_path.read_text(encoding="utf-8"))
    source_id, original = next(iter(paths.items()))
    colon_source = bundle_dir / "report:2026.pdf"
    shutil.move(str(bundle_dir / original), str(colon_source))
    paths[source_id] = colon_source.name
    paths_path.write_text(json.dumps(paths), encoding="utf-8")
    hub_path = bundle_dir / "hub.html"

    assert html_main(_relative_mode_args(bundle_dir, hub_path)) == 0
    targets = _resolved_link_targets(hub_path)
    assert colon_source.resolve() in targets
    assert all(target.is_file() for target in targets)


def test_relative_link_mode_resolves_from_replaced_symlink_location(tmp_path: Path) -> None:
    bundle_dir = tmp_path / "bundle"
    shutil.copytree(MOSAIC_FIXTURE, bundle_dir)
    # The old target sits beside the sources, so a base taken from it is accepted but wrong.
    old_hub = bundle_dir / "source" / "old.html"
    old_hub.write_text("old hub", encoding="utf-8")
    hub_path = bundle_dir / "hub.html"
    hub_path.symlink_to(old_hub)

    assert html_main(_relative_mode_args(bundle_dir, hub_path, "--force")) == 0
    assert not hub_path.is_symlink()
    assert old_hub.read_text(encoding="utf-8") == "old hub"

    moved_dir = tmp_path / "relocated"
    shutil.move(str(bundle_dir), str(moved_dir))
    assert all(target.is_file() for target in _resolved_link_targets(moved_dir / "hub.html"))
