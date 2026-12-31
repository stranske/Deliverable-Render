"""The packaged contract and projected pointers agree with the fleet schema."""

import hashlib
import json
import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from deliverable_render.cli.render_docx import main as docx_main
from deliverable_render.cli.render_html import main as html_main
from deliverable_render.cli.render_pptx import main as pptx_main
from deliverable_render.store.communication import CommunicationRenderError, adapt_store
from deliverable_render.store.schema import evidence_schema
from deliverable_render.store.validate import (
    EvidenceDigestConflictError,
    EvidencePageConflictError,
    project_evidence,
    validate_store,
)
from deliverable_render.store.validate import main as validate_main

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/stores"


def test_store_evidence_projects_to_schema():
    shared = json.loads(
        (ROOT / "docs/contracts/schemas/evidence-object-v1.schema.json").read_text()
    )
    assert evidence_schema() == shared
    pointer = json.loads((FIXTURES / "valid_evidence_store.json").read_text())["entries"][0][
        "mentions"
    ][0]["src"]
    first = project_evidence(pointer, fact_ref="entries/entry-1/mentions/0")
    assert first == project_evidence(pointer, fact_ref="entries/entry-1/mentions/0")
    assert first["source_id"] == "doc-1"
    assert first["excerpt"] == "Assets of $36B"
    assert first["fact_ref"] == "entries/entry-1/mentions/0"
    assert first["locator"]["page"] == 3
    assert list(Draft202012Validator(shared).iter_errors(first)) == []
    assert validate_store(FIXTURES / "valid_evidence_store.json").valid


def test_publication_src_projects_with_pub_fact_ref():
    pointer = {
        "stable_id": "doc-1",
        "method": "parser",
        "quote": "Published excerpt",
        "page": 2,
        "confidence": 0.9,
    }
    projected = project_evidence(pointer, fact_ref="entries/entry-1/pub")
    assert projected["fact_ref"] == "entries/entry-1/pub"
    assert projected["confidence"] == 0.9
    assert projected["locator"]["page"] == 2
    assert list(Draft202012Validator(evidence_schema()).iter_errors(projected)) == []


def test_publication_src_rejects_conflicting_native_fact_ref(tmp_path):
    data = json.loads((FIXTURES / "valid_evidence_store.json").read_text())
    data["entries"][0]["pub"]["src"] = {
        "schema_version": "evidence-object/v1",
        "evidence_id": "sha256:deadbeef",
        "fact_ref": "entries/wrong/pub",
        "source_id": "doc-1",
        "method": "parser",
        "excerpt": "Published excerpt",
    }
    path = tmp_path / "bad-pub.json"
    path.write_text(json.dumps(data))
    issues = validate_store(path).issues
    assert any(issue.code == "evidence-projection" and "/pub/src" in issue.path for issue in issues)


def test_nonfinite_json_constant_rejected(tmp_path):
    path = tmp_path / "nan.json"
    path.write_text(
        '{"fund": {}, "periods": [], "entries": [], "themes": [], "documents": [], "gaps": [], "bps": NaN}'
    )
    report = validate_store(path)
    assert any(issue.code == "input" for issue in report.issues)


def test_missing_method_cannot_be_fabricated(tmp_path):
    data = json.loads((FIXTURES / "valid_evidence_store.json").read_text())
    del data["entries"][0]["mentions"][0]["src"]["method"]
    path = tmp_path / "missing-method.json"
    path.write_text(json.dumps(data))
    assert any(issue.code == "evidence-projection" for issue in validate_store(path).issues)


def test_both_cli_entry_paths_return_failure_for_orphan():
    bad = FIXTURES / "orphan_entry_id.json"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    commands = [
        [sys.executable, str(ROOT / "scripts/validate_structured_store.py"), str(bad)],
        [sys.executable, "-m", "deliverable_render.store.validate", str(bad)],
    ]
    for command in commands:
        result = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
        assert result.returncode == 1
        assert "entry-typo" in result.stdout


def test_cli_success_for_valid_store():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts/validate_structured_store.py"),
            str(FIXTURES / "valid_evidence_store.json"),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_packaged_console_entry_rejects_orphan(tmp_path):
    wheel_dir = tmp_path / "wheels"
    install_dir = tmp_path / "site"
    wheel_dir.mkdir()
    install_dir.mkdir()
    build = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            ".",
            "--no-build-isolation",
            "--no-deps",
            "-w",
            str(wheel_dir),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert build.returncode == 0, build.stdout + build.stderr
    wheel = next(wheel_dir.glob("deliverable_render-*.whl"))
    install = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--target",
            str(install_dir),
            str(wheel),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert install.returncode == 0, install.stdout + install.stderr
    env = {**os.environ, "PYTHONPATH": str(install_dir)}
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "deliverable_render.store.validate",
            str(FIXTURES / "orphan_entry_id.json"),
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert result.returncode == 1
    assert "entry-typo" in result.stdout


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
        (2.0, 9),
    ],
)
@pytest.mark.parametrize("excerpt", ["Assets of $36B", "", None], ids=["quoted", "empty", "null"])
@pytest.mark.parametrize("location", ["mentions", "pub"])
def test_native_pages_validate_without_mutating_provenance(
    tmp_path, page, document_page, excerpt, location
):
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    parent = (
        data["entries"][0]["mentions"][0] if location == "mentions" else data["entries"][0]["pub"]
    )
    fact_ref = "entries/entry-1/mentions/0" if location == "mentions" else "entries/entry-1/pub"
    pointer = project_evidence(parent["src"], fact_ref=fact_ref)
    pointer["locator"]["page"] = page
    # Page agreement applies even when there is no source quotation.
    pointer["excerpt"] = excerpt
    if document_page is not None:
        pointer["document_ref"] = {
            "sha256": "a" * 64,
            "doc_key": "manager:test/manager_letter/2026-10-01",
            "doc_type": "manager_letter",
            "page": document_page,
            "text_basis": "native",
        }
    parent["src"] = pointer
    original = deepcopy(data)
    path = tmp_path / "native.json"
    path.write_text(json.dumps(data))
    original_bytes = path.read_bytes()

    assert list(Draft202012Validator(evidence_schema()).iter_errors(pointer)) == []
    report = validate_store(path)
    if document_page is not None and int(page) != int(document_page):
        assert not report.valid, "conflicting native page anchors must fail validation"
        pointer_path = (
            "/entries/0/mentions/0/src" if location == "mentions" else "/entries/0/pub/src"
        )
        assert [(issue.code, issue.path) for issue in report.issues] == [
            ("evidence-page-conflict", f"{pointer_path}/locator/page")
        ]
        message = f"locator.page={page} conflicts with document_ref.page={document_page}"
        assert report.issues[0].message == message
        with pytest.raises(ValueError) as caught:
            project_evidence(pointer, fact_ref=fact_ref)
        assert isinstance(caught.value, EvidencePageConflictError)
        assert str(caught.value) == message
    else:
        assert report.valid, report.issues
        assert project_evidence(pointer, fact_ref=fact_ref) == pointer
    assert data == original
    assert path.read_bytes() == original_bytes


@pytest.mark.parametrize("page,document_page", [(0, 9), (9, 0), (2, 9.0)])
@pytest.mark.parametrize("location", ["mentions", "pub"])
@pytest.mark.parametrize("entrypoint", ["module", "script"])
def test_native_pages_validation_cli_reports_conflicting_pointer(
    tmp_path, page, document_page, location, entrypoint
):
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    parent = (
        data["entries"][0]["mentions"][0] if location == "mentions" else data["entries"][0]["pub"]
    )
    fact_ref = "entries/entry-1/mentions/0" if location == "mentions" else "entries/entry-1/pub"
    pointer = project_evidence(parent["src"], fact_ref=fact_ref)
    pointer["locator"]["page"] = page
    pointer["document_ref"] = {
        "sha256": "a" * 64,
        "doc_key": "manager:test/manager_letter/2026-10-01",
        "doc_type": "manager_letter",
        "page": document_page,
        "text_basis": "native",
    }
    parent["src"] = pointer
    path = tmp_path / "conflicting-native-pages.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    original_bytes = path.read_bytes()
    command = (
        [sys.executable, "-m", "deliverable_render.store.validate"]
        if entrypoint == "module"
        else [sys.executable, str(ROOT / "scripts/validate_structured_store.py")]
    )

    result = subprocess.run(
        [*command, str(path)],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT / "src")},
        check=False,
        timeout=30,
    )

    pointer_path = "/entries/0/mentions/0/src" if location == "mentions" else "/entries/0/pub/src"
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"evidence-page-conflict {pointer_path}/locator/page: "
        f"locator.page={page} conflicts with document_ref.page={document_page}"
    ]
    assert result.stderr == ""
    assert path.read_bytes() == original_bytes
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("page,document_page", [(0, True), (False, 1), (0, 1.5), (1.5, 0)])
@pytest.mark.parametrize("location", ["mentions", "pub"])
def test_native_page_type_errors_are_not_conflicts(tmp_path, page, document_page, location):
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    parent = (
        data["entries"][0]["mentions"][0] if location == "mentions" else data["entries"][0]["pub"]
    )
    fact_ref = "entries/entry-1/mentions/0" if location == "mentions" else "entries/entry-1/pub"
    pointer = project_evidence(parent["src"], fact_ref=fact_ref)
    pointer["locator"]["page"] = page
    pointer["document_ref"] = {
        "sha256": "a" * 64,
        "doc_key": "manager:test/manager_letter/2026-10-01",
        "doc_type": "manager_letter",
        "page": document_page,
        "text_basis": "native",
    }
    parent["src"] = pointer
    original = deepcopy(pointer)
    path = tmp_path / "invalid-page-type.json"
    path.write_text(json.dumps(data))
    original_bytes = path.read_bytes()

    # Projection only compares integer anchors; the schema owns invalid types.
    assert project_evidence(pointer, fact_ref=fact_ref) == original
    report = validate_store(path)
    assert not report.valid
    assert all(issue.code != "evidence-page-conflict" for issue in report.issues)
    pointer_path = "/entries/0/mentions/0/src" if location == "mentions" else "/entries/0/pub/src"
    field = "locator" if type(page) is not int else "document_ref"
    assert any(
        issue.code == "evidence-schema" and issue.path == f"{pointer_path}/{field}/page"
        for issue in report.issues
    )
    assert pointer == original
    assert path.read_bytes() == original_bytes


_CONTENT_SHA = hashlib.sha256(b"native-digest-projection-fixture").hexdigest()


def _document_ref_block(sha256: str, *, page: int = 0) -> dict[str, object]:
    return {
        "sha256": sha256,
        "doc_key": "manager:test/manager_letter/2026-10-01",
        "doc_type": "manager_letter",
        "page": page,
        "text_basis": "native",
    }


def _native_digest_store(
    location: str, *, document_sha: str | None
) -> tuple[dict[str, object], str]:
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    parent = (
        data["entries"][0]["mentions"][0] if location == "mentions" else data["entries"][0]["pub"]
    )
    fact_ref = "entries/entry-1/mentions/0" if location == "mentions" else "entries/entry-1/pub"
    pointer: dict[str, object] = {
        "schema_version": "evidence-object/v1",
        "evidence_id": "ev-native-digest",
        "fact_ref": fact_ref,
        "source_id": _CONTENT_SHA,
        "method": "parser",
        "excerpt": "Assets of $36B",
        "locator": {"page": 0},
    }
    if document_sha is not None:
        pointer["document_ref"] = _document_ref_block(document_sha)
    parent["src"] = pointer
    data["documents"] = [
        {"stable_id": _CONTENT_SHA, "name": "synthetic.pdf"},
        {"name": "doc-1", "date": "2025-01-01"},
    ]
    return data, fact_ref


@pytest.mark.parametrize("document_sha", [None, _CONTENT_SHA], ids=["omitted", "matching"])
@pytest.mark.parametrize("location", ["mentions", "pub"])
def test_native_document_ref_sha256_validates_without_mutating(
    tmp_path: Path, document_sha: str | None, location: str
) -> None:
    data, fact_ref = _native_digest_store(location, document_sha=document_sha)
    original = deepcopy(data)
    path = tmp_path / "native-digest.json"
    path.write_text(json.dumps(data))
    original_bytes = path.read_bytes()

    parent = (
        data["entries"][0]["mentions"][0] if location == "mentions" else data["entries"][0]["pub"]
    )
    report = validate_store(path)
    assert report.valid, report.issues
    assert project_evidence(parent["src"], fact_ref=fact_ref) == parent["src"]
    assert data == original
    assert path.read_bytes() == original_bytes


@pytest.mark.parametrize("location", ["mentions", "pub"])
def test_native_document_ref_sha256_mismatch_is_rejected(tmp_path: Path, location: str) -> None:
    other_sha = "f" * 64
    data, fact_ref = _native_digest_store(location, document_sha=other_sha)
    path = tmp_path / "conflicting-digest.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    original_bytes = path.read_bytes()
    pointer_path = "/entries/0/mentions/0/src" if location == "mentions" else "/entries/0/pub/src"

    report = validate_store(path)
    assert not report.valid
    digest_issues = [
        (issue.code, issue.path)
        for issue in report.issues
        if issue.code == "evidence-digest-conflict"
    ]
    assert digest_issues == [("evidence-digest-conflict", f"{pointer_path}/document_ref/sha256")]
    message = f"source_id={_CONTENT_SHA} conflicts with document_ref.sha256={other_sha}"
    assert report.issues[0].message == message
    pointer = (
        data["entries"][0]["mentions"][0]["src"]
        if location == "mentions"
        else data["entries"][0]["pub"]["src"]
    )
    with pytest.raises(EvidenceDigestConflictError) as caught:
        project_evidence(pointer, fact_ref=fact_ref)
    assert str(caught.value) == message
    assert path.read_bytes() == original_bytes


def test_legacy_source_id_ignores_document_ref_sha256(tmp_path: Path) -> None:
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    parent = data["entries"][0]["mentions"][0]
    fact_ref = "entries/entry-1/mentions/0"
    pointer = project_evidence(parent["src"], fact_ref=fact_ref)
    pointer["document_ref"] = _document_ref_block("b" * 64, page=pointer["locator"]["page"])
    parent["src"] = pointer
    path = tmp_path / "legacy-doc.json"
    path.write_text(json.dumps(data))

    assert project_evidence(pointer, fact_ref=fact_ref) == pointer
    report = validate_store(path)
    assert report.valid, [
        issue for issue in report.issues if issue.code == "evidence-digest-conflict"
    ]


@pytest.mark.parametrize("locator", ["bad", 1, [{"page": 0}], True, None])
def test_malformed_native_locator_container_reports_diagnostic(tmp_path, capsys, locator):
    data = json.loads((FIXTURES / "communication_render.json").read_text())
    mention = data["entries"][0]["mentions"][0]
    fact_ref = "entries/entry-1/mentions/0"
    pointer = project_evidence(mention["src"], fact_ref=fact_ref)
    pointer["locator"] = locator
    mention["src"] = pointer
    store_path = tmp_path / "malformed-native-locator.json"
    store_path.write_text(json.dumps(data), encoding="utf-8")

    diagnostic_path = "/entries/0/mentions/0/src/locator"
    assert validate_main([str(store_path)]) == 1
    validation = capsys.readouterr()
    assert validation.out.startswith(f"evidence-schema {diagnostic_path}: ")
    assert len(validation.out.splitlines()) == 1
    assert validation.err == ""

    paths_path = FIXTURES / "communication_paths.json"
    with pytest.raises(CommunicationRenderError, match=f"{fact_ref}/locator"):
        adapt_store(data, json.loads(paths_path.read_text()))

    common_args = ["--store", str(store_path), "--document-paths", str(paths_path)]
    renderer_commands = [
        (html_main, "hub.html", []),
        (
            pptx_main,
            "deck.pptx",
            [
                "--manifest",
                str(FIXTURES / "communication_deck.json"),
                "--template",
                str(FIXTURES.parent / "deck" / "synthetic_template.pptx"),
            ],
        ),
        (
            docx_main,
            "memo.docx",
            [
                "--profile",
                "communication-synthesis",
                "--memo-overlay",
                str(FIXTURES / "communication_memo.json"),
            ],
        ),
    ]
    for render_main, filename, extra_args in renderer_commands:
        output = tmp_path / filename
        assert render_main([*common_args, *extra_args, "--out", str(output)]) == 2
        render_error = capsys.readouterr().err
        assert f"store validation: {diagnostic_path}: " in render_error
        assert "Traceback" not in render_error
        assert not output.exists()
