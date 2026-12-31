"""Join test: validate and render the store imported from the producers' real-document runs.

The committed folder is written by ``scripts/refresh_upstream_fixtures.py`` from the
``real_documents`` set in ``tests/fixtures/upstream/PINS.json``: Doc-Lineage reads the
Rhode Island Treasury staff memo on BPEA Private Equity Fund IX, Inv-Man-Intake reads the
New Jersey Division of Investment memo on the same fund, and Manager-Mosaic imports both.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import shutil
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from deliverable_render.cli.render_html import main as html_main
from deliverable_render.store.validate import validate_store

UPSTREAM_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "upstream"
FIXTURE_DIR = UPSTREAM_DIR / "mosaic-output-real-documents"
PINS_PATH = UPSTREAM_DIR / "PINS.json"
JOINS_PATH = Path(__file__).resolve().parents[2] / "interop" / "joins.json"

RI_MEMO = "176555769998f0823e4e3cc7545d3f65a327cdfa0f8ab6abbecb19b300db1dc3"
NJ_MEMO = "7b1a46c2df6ab3663296d3d5a8603f24418d80a037697328db5e927040b54cc3"
# (source document, one-based evidence page, producer, value) for each mention.
EXPECTED_MENTIONS = sorted(
    [
        (RI_MEMO, 3, "stranske/Doc-Lineage", 0.0155),
        (RI_MEMO, 3, "stranske/Doc-Lineage", 0.0135),
        (NJ_MEMO, 4, "stranske/Inv-Man-Intake", 0.017),
    ]
)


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


def _store() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (FIXTURE_DIR / "render-store.json").read_text(encoding="utf-8")
    )
    return data


def test_real_document_store_validates() -> None:
    store_path = FIXTURE_DIR / "render-store.json"
    store_data = _store()

    report = validate_store(store_path)
    assert report.issues == []
    assert report.valid
    assert store_data["schema_version"] == "render-store/v1"
    assert len(store_data["entries"]) == 1
    assert store_data["entries"][0]["id"] == "fees.management_fee_rate"
    mentions = store_data["entries"][0]["mentions"]
    assert len(mentions) == 3
    assert (
        sorted(
            (
                mention["src"]["source_id"],
                int(mention["src"]["locator"]["page"]) + 1,
                mention["producer"],
                mention["value"],
            )
            for mention in mentions
        )
        == EXPECTED_MENTIONS
    )


def test_real_document_store_links_each_memo_at_its_fee_page(tmp_path: Path) -> None:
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

    paths_data: dict[str, str] = json.loads(
        (FIXTURE_DIR / "document-paths.json").read_text(encoding="utf-8")
    )
    collector = _LinkCollector()
    collector.feed(html)

    for source_id, page in ((RI_MEMO, 3), (NJ_MEMO, 4)):
        expected = f"{(FIXTURE_DIR / paths_data[source_id]).resolve().as_uri()}#page={page}"
        assert expected in collector.hrefs


def test_swapped_document_paths_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    copy_root = tmp_path / "mosaic-output-real-documents"
    shutil.copytree(FIXTURE_DIR, copy_root)
    output_path = tmp_path / "hub.html"
    common = [
        "--store",
        str(copy_root / "render-store.json"),
        "--document-paths",
        str(copy_root / "document-paths.json"),
        "--document-root",
        str(copy_root),
        "--out",
        str(output_path),
    ]
    assert html_main(common) == 0
    before = output_path.read_bytes()

    paths_path = copy_root / "document-paths.json"
    paths_data: dict[str, str] = json.loads(paths_path.read_text(encoding="utf-8"))
    keys = sorted(paths_data)
    paths_data[keys[0]], paths_data[keys[1]] = paths_data[keys[1]], paths_data[keys[0]]
    paths_path.write_text(json.dumps(paths_data, indent=2) + "\n", encoding="utf-8")

    exit_code = html_main([*common, "--force"])
    assert exit_code == 2
    err = capsys.readouterr().err
    assert RI_MEMO in err
    assert NJ_MEMO in err
    swapped_path = str((copy_root / paths_data[RI_MEMO]).resolve())
    assert swapped_path in err or paths_data[RI_MEMO] in err
    assert output_path.read_bytes() == before


def test_missing_local_document_still_renders(tmp_path: Path) -> None:
    copy_root = tmp_path / "mosaic-output-real-documents"
    shutil.copytree(FIXTURE_DIR, copy_root)
    paths_data: dict[str, str] = json.loads(
        (copy_root / "document-paths.json").read_text(encoding="utf-8")
    )
    (copy_root / paths_data[RI_MEMO]).unlink()

    exit_code = html_main(
        [
            "--store",
            str(copy_root / "render-store.json"),
            "--document-paths",
            str(copy_root / "document-paths.json"),
            "--document-root",
            str(copy_root),
            "--out",
            str(tmp_path / "hub.html"),
        ]
    )
    assert exit_code == 0
    assert (tmp_path / "hub.html").is_file()


def test_real_document_store_without_schema_version_is_refused(tmp_path: Path) -> None:
    copy_root = tmp_path / "mosaic-output-real-documents"
    shutil.copytree(FIXTURE_DIR, copy_root)

    store_path = copy_root / "render-store.json"
    store_data: dict[str, Any] = json.loads(store_path.read_text(encoding="utf-8"))
    del store_data["schema_version"]
    store_path.write_text(json.dumps(store_data, indent=2), encoding="utf-8")

    report = validate_store(store_path)
    assert not report.valid

    exit_code = html_main(
        [
            "--store",
            str(store_path),
            "--document-paths",
            str(copy_root / "document-paths.json"),
            "--document-root",
            str(copy_root),
            "--out",
            str(tmp_path / "hub.html"),
        ]
    )
    assert exit_code == 2


def test_real_document_store_matches_its_pin() -> None:
    pins = json.loads(PINS_PATH.read_text(encoding="utf-8"))
    assert _sha256_file(FIXTURE_DIR / "render-store.json") == pins["real_documents"]["store_sha256"]

    paths_data: dict[str, str] = json.loads(
        (FIXTURE_DIR / "document-paths.json").read_text(encoding="utf-8")
    )
    assert sorted(paths_data) == sorted([RI_MEMO, NJ_MEMO])
    for source_id, rel_path in paths_data.items():
        file_path = FIXTURE_DIR / rel_path
        assert file_path.is_file()
        assert _sha256_file(file_path) == source_id


def test_joins_file_declares_j3r() -> None:
    joins_doc = json.loads(JOINS_PATH.read_text(encoding="utf-8"))
    real = [
        join
        for join in joins_doc.get("joins", [])
        if join.get("stage") == "real_documents"
        and join.get("upstream") == "stranske/Manager-Mosaic"
    ]
    assert [join["id"] for join in real] == ["J3R"]
    join = real[0]

    module_suffix, test_name = str(join["test"]).split("::", 1)
    assert module_suffix.endswith(Path(__file__).name)
    assert test_name in globals()
    assert inspect.isfunction(globals()[test_name])
