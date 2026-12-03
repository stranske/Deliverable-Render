"""Join test: render the store Manager-Mosaic's importer wrote from the two reference runs."""

from __future__ import annotations

import hashlib
import json
import shutil
from html.parser import HTMLParser
from pathlib import Path

from deliverable_render.cli.render_html import main as html_main
from deliverable_render.store.validate import validate_store


REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "upstream" / "mosaic-output"
PINS_FILE = REPO_ROOT / "tests" / "fixtures" / "upstream" / "PINS.json"


class _LinkCollector(HTMLParser):
    """HTML parser that collects all href attributes from <a> tags."""

    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        for name, value in attrs:
            if name == "href" and value is not None:
                self.hrefs.append(value)


def _load_pins() -> dict:
    """Load the PINS.json file."""
    with open(PINS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def test_committed_store_validates() -> None:
    """Assert validate_store on the committed render-store.json reports no issues."""
    render_store_path = FIXTURE_DIR / "render-store.json"
    assert render_store_path.exists(), f"render-store.json not found at {render_store_path}"

    # Load and validate
    report = validate_store(render_store_path)
    assert report.issues == [], f"Expected no validation issues, got: {report.issues}"
    assert report.valid

    # Check schema version
    with open(render_store_path, "r", encoding="utf-8") as f:
        store_data = json.load(f)
    assert store_data["schema_version"] == "render-store/v1"

    # Check entry
    assert "entries" in store_data
    assert len(store_data["entries"]) == 1
    entry = store_data["entries"][0]
    assert entry["id"] == "fees.management_fee_rate"
    assert len(entry["mentions"]) == 3


def test_committed_store_renders_a_link_to_each_source_page(tmp_path: Path) -> None:
    """Run render-html-hub and assert it produces links to each source page."""
    render_store_path = FIXTURE_DIR / "render-store.json"
    document_paths_path = FIXTURE_DIR / "document-paths.json"
    output_path = tmp_path / "hub.html"

    assert render_store_path.exists(), f"render-store.json not found at {render_store_path}"
    assert document_paths_path.exists(), f"document-paths.json not found at {document_paths_path}"

    # Load the store and document paths
    with open(render_store_path, "r", encoding="utf-8") as f:
        store_data = json.load(f)
    with open(document_paths_path, "r", encoding="utf-8") as f:
        document_paths = json.load(f)

    # Run the CLI
    exit_code = html_main(
        [
            "--store",
            str(render_store_path),
            "--document-paths",
            str(document_paths_path),
            "--document-root",
            str(FIXTURE_DIR),
            "--out",
            str(output_path),
        ]
    )
    assert exit_code == 0, f"render-html-hub exited with code {exit_code}"
    assert output_path.exists(), f"Output file not created at {output_path}"

    # Parse the HTML
    html = output_path.read_text(encoding="utf-8")
    collector = _LinkCollector()
    collector.feed(html)

    # Get the entry and its mentions
    entry = store_data["entries"][0]
    mentions = entry["mentions"]

    # For each mention, check the link
    for mention in mentions:
        src = mention["src"]
        source_id = src["source_id"]
        page_index = src["locator"]["page"]
        expected_page = page_index + 1  # Convert from 0-based to 1-based

        # The document path for this source_id
        doc_path = document_paths[source_id]
        # Resolve the absolute path
        abs_doc_path = (FIXTURE_DIR / doc_path).resolve()
        expected_link = f"{abs_doc_path.as_uri()}#page={expected_page}"

        assert expected_link in collector.hrefs, (
            f"Expected link {expected_link} not found in {collector.hrefs}"
        )

    # Check the text
    assert "Sources differ." in html, "Expected 'Sources differ.' text in HTML"


def test_store_without_schema_version_is_refused(tmp_path: Path) -> None:
    """Copy the committed folder, remove schema_version, and assert validation fails."""
    # Copy the committed folder to tmp_path
    copied_dir = tmp_path / "mosaic-output-copy"
    shutil.copytree(FIXTURE_DIR, copied_dir)

    # Remove schema_version from the copy
    copied_store_path = copied_dir / "render-store.json"
    with open(copied_store_path, "r", encoding="utf-8") as f:
        store_data = json.load(f)
    del store_data["schema_version"]
    with open(copied_store_path, "w", encoding="utf-8") as f:
        json.dump(store_data, f, indent=2)
        f.write("\n")

    # Validate the copy - should fail
    report = validate_store(copied_store_path)
    assert not report.valid, "Expected validation to fail without schema_version"
    assert any(
        "fact_ref does not match the enclosing store location" in issue.message
        for issue in report.issues
    ), f"Expected 'fact_ref does not match' error, got: {report.issues}"

    # Try to render - should fail with exit code 2
    copied_document_paths = copied_dir / "document-paths.json"
    output_path = tmp_path / "hub.html"
    exit_code = html_main(
        [
            "--store",
            str(copied_store_path),
            "--document-paths",
            str(copied_document_paths),
            "--document-root",
            str(copied_dir),
            "--out",
            str(output_path),
        ]
    )
    assert exit_code == 2, f"Expected exit code 2, got {exit_code}"


def test_committed_store_matches_its_pin_and_join_is_declared() -> None:
    """Assert the committed store matches its pin and the join is declared."""
    pins = _load_pins()
    render_store_path = FIXTURE_DIR / "render-store.json"
    document_paths_path = FIXTURE_DIR / "document-paths.json"
    joins_path = REPO_ROOT / "interop" / "joins.json"

    # Check render-store.json hash matches store_sha256 in PINS.json
    with open(render_store_path, "rb") as f:
        render_store_content = f.read()
    render_store_hash = hashlib.sha256(render_store_content).hexdigest()
    assert render_store_hash == pins["store_sha256"], (
        f"render-store.json hash {render_store_hash} does not match PINS.json store_sha256 {pins['store_sha256']}"
    )

    # Check every value in document-paths.json is a relative path to a committed file
    # whose SHA-256 equals its key
    with open(document_paths_path, "r", encoding="utf-8") as f:
        document_paths = json.load(f)

    for source_id, relative_path in document_paths.items():
        # Check the file exists
        file_path = FIXTURE_DIR / relative_path
        assert file_path.exists(), f"File {file_path} does not exist"

        # Check the hash
        with open(file_path, "rb") as f:
            file_content = f.read()
        file_hash = hashlib.sha256(file_content).hexdigest()
        assert file_hash == source_id, (
            f"File {file_path} hash {file_hash} does not match expected {source_id}"
        )

    # Check interop/joins.json exists and has the expected join
    assert joins_path.exists(), f"interop/joins.json not found at {joins_path}"
    with open(joins_path, "r", encoding="utf-8") as f:
        joins_data = json.load(f)

    assert "joins" in joins_data
    assert len(joins_data["joins"]) == 1
    join = joins_data["joins"][0]
    assert join["id"] == "J3"
    assert join["stage"] == "fixtures"
    assert join["upstream"] == "stranske/Manager-Mosaic"
    assert join["test"] == "tests/store/test_join_mosaic_output.py::test_committed_store_renders_a_link_to_each_source_page"
