"""Join test: validate and render Manager-Mosaic's committed mosaic-output fixture."""

from __future__ import annotations

import hashlib
import inspect
import json
import shutil
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from pptx import Presentation

from deliverable_render.cli.render_docx import main as docx_main
from deliverable_render.cli.render_html import main as html_main
from deliverable_render.cli.render_pptx import main as pptx_main
from deliverable_render.store.validate import validate_store

UPSTREAM_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "upstream"
FIXTURE_DIR = UPSTREAM_DIR / "mosaic-output"
PINS_PATH = UPSTREAM_DIR / "PINS.json"
JOINS_PATH = Path(__file__).resolve().parents[2] / "interop" / "joins.json"
DECK_TEMPLATE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "deck" / "synthetic_template.pptx"
)
MOSAIC_DECK_MANIFEST = {
    "slides": [
        {
            "slide_id": "thesis",
            "title": "Management fee rate",
            "layout": "Title and Content",
            "source": "record:fees.management_fee_rate/thesis",
        }
    ]
}
MOSAIC_MEMO_OVERLAY = {
    "period_prior": "2024-06-30",
    "period_current": "2026-03-04",
    "changes": [
        {
            "canonical_section": "Fees",
            "change_type": "Change",
            "tier": "T1",
            "prior_text": "1.75% a year (Commitment Period), then 1.25% thereafter",
            "current_text": "1.25% a year",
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


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_committed_store_validates() -> None:
    store_path = FIXTURE_DIR / "render-store.json"
    store_data = json.loads(store_path.read_text(encoding="utf-8"))

    report = validate_store(store_path)
    assert report.issues == []
    assert report.valid
    assert store_data["schema_version"] == "render-store/v1"
    assert len(store_data["entries"]) == 1
    assert store_data["entries"][0]["id"] == "fees.management_fee_rate"
    assert len(store_data["entries"][0]["mentions"]) == 3


def test_committed_store_renders_a_link_to_each_source_page(tmp_path: Path) -> None:
    output_path = tmp_path / "hub.html"
    exit_code = html_main(
        [
            "--store",
            str(FIXTURE_DIR / "render-store.json"),
            "--document-paths",
            str(FIXTURE_DIR / "document-paths.json"),
            "--document-root",
            str(FIXTURE_DIR),
            "--out",
            str(output_path),
        ]
    )
    assert exit_code == 0

    html = output_path.read_text(encoding="utf-8")
    assert "Sources differ." in html

    store_data = json.loads((FIXTURE_DIR / "render-store.json").read_text(encoding="utf-8"))
    paths_data: dict[str, str] = json.loads(
        (FIXTURE_DIR / "document-paths.json").read_text(encoding="utf-8")
    )

    collector = _LinkCollector()
    collector.feed(html)

    for mention in store_data["entries"][0]["mentions"]:
        source_id = mention["src"]["source_id"]
        rel_path = paths_data[source_id]
        page_one_based = int(mention["src"]["locator"]["page"]) + 1
        expected = f"{(FIXTURE_DIR / rel_path).resolve().as_uri()}#page={page_one_based}"
        assert expected in collector.hrefs


def test_store_without_schema_version_is_refused(tmp_path: Path) -> None:
    copy_root = tmp_path / "mosaic-output"
    shutil.copytree(FIXTURE_DIR, copy_root)

    store_path = copy_root / "render-store.json"
    store_data: dict[str, Any] = json.loads(store_path.read_text(encoding="utf-8"))
    del store_data["schema_version"]
    store_path.write_text(json.dumps(store_data, indent=2), encoding="utf-8")

    report = validate_store(store_path)
    assert not report.valid

    output_path = tmp_path / "hub.html"
    exit_code = html_main(
        [
            "--store",
            str(store_path),
            "--document-paths",
            str(copy_root / "document-paths.json"),
            "--document-root",
            str(copy_root),
            "--out",
            str(output_path),
        ]
    )
    assert exit_code == 2


def test_weekly_review_support_the_shared_document_root_in_deck_and_communication_memo_rendering(
    tmp_path: Path,
) -> None:
    store_path = FIXTURE_DIR / "render-store.json"
    paths_path = FIXTURE_DIR / "document-paths.json"
    paths_data: dict[str, str] = json.loads(paths_path.read_text(encoding="utf-8"))
    source_digests = {
        FIXTURE_DIR / rel: _sha256_file(FIXTURE_DIR / rel) for rel in paths_data.values()
    }

    manifest_path = tmp_path / "deck-manifest.json"
    manifest_path.write_text(json.dumps(MOSAIC_DECK_MANIFEST), encoding="utf-8")
    memo_path = tmp_path / "memo-overlay.json"
    memo_path.write_text(json.dumps(MOSAIC_MEMO_OVERLAY), encoding="utf-8")
    deck_out = tmp_path / "mosaic-deck.pptx"
    memo_out = tmp_path / "mosaic-memo.docx"

    common = [
        "--store",
        str(store_path),
        "--document-paths",
        str(paths_path),
    ]
    assert (
        docx_main(
            [
                *common,
                "--document-root",
                str(FIXTURE_DIR),
                "--profile",
                "legacy",
                "--out",
                str(tmp_path / "legacy.docx"),
            ]
        )
        == 2
    )
    assert (
        pptx_main(
            [
                *common,
                "--manifest",
                str(manifest_path),
                "--template",
                str(DECK_TEMPLATE),
                "--out",
                str(deck_out),
            ]
        )
        == 2
    )
    assert not deck_out.exists()

    root_args = [*common, "--document-root", str(FIXTURE_DIR)]
    assert (
        pptx_main(
            [
                *root_args,
                "--manifest",
                str(manifest_path),
                "--template",
                str(DECK_TEMPLATE),
                "--out",
                str(deck_out),
            ]
        )
        == 0
    )
    assert len(Presentation(deck_out).slides) == 1

    assert (
        docx_main(
            [
                *root_args,
                "--profile",
                "communication-synthesis",
                "--memo-overlay",
                str(memo_path),
                "--out",
                str(memo_out),
            ]
        )
        == 0
    )
    assert memo_out.is_file()

    for path, digest in source_digests.items():
        assert path.is_file()
        assert _sha256_file(path) == digest


def test_committed_store_matches_its_pin_and_join_is_declared() -> None:
    pins = json.loads(PINS_PATH.read_text(encoding="utf-8"))
    store_path = FIXTURE_DIR / "render-store.json"
    assert _sha256_file(store_path) == pins["store_sha256"]

    paths_data: dict[str, str] = json.loads(
        (FIXTURE_DIR / "document-paths.json").read_text(encoding="utf-8")
    )
    for source_id, rel_path in paths_data.items():
        file_path = FIXTURE_DIR / rel_path
        assert file_path.is_file()
        assert _sha256_file(file_path) == source_id

    joins_doc = json.loads(JOINS_PATH.read_text(encoding="utf-8"))
    joins = [join for join in joins_doc.get("joins", []) if join.get("id") == "J3"]
    assert len(joins) == 1
    join = joins[0]
    assert join["stage"] == "fixtures"
    assert join["upstream"] == "stranske/Manager-Mosaic"

    test_ref = str(join["test"])
    module_suffix, test_name = test_ref.split("::", 1)
    assert module_suffix.endswith(Path(__file__).name)
    assert test_name in globals()
    assert inspect.isfunction(globals()[test_name])
