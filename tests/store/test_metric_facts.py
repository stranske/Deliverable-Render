"""Tests for adapting computed metric fact sets and rendering them to HTML."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import statistics
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from deliverable_render.cli.render_metrics import main as render_metrics_main
from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store import StoreValidationError
from deliverable_render.store.metric_facts import adapt_metric_facts

PINNED_TREND_METRICS_DIR = (
    Path(__file__).resolve().parents[1] / "fixtures" / "upstream" / "trend-metrics-real-documents"
)


def _copy_pinned_trend_metrics(tmp_path: Path) -> tuple[Path, Path, Path]:
    metrics_path = tmp_path / "metrics-facts.json"
    returns_path = tmp_path / "returns-facts.json"
    shutil.copyfile(PINNED_TREND_METRICS_DIR / "metrics-facts.json", metrics_path)
    shutil.copyfile(PINNED_TREND_METRICS_DIR / "returns-facts.json", returns_path)
    return metrics_path, returns_path, Path("/frtib")


def _probe_metric_unit_validation(metrics_path: Path, returns_path: Path, doc_root: Path) -> None:
    payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    probe_facts = [dict(fact) for fact in payload["facts"]]
    probe_facts[0]["unit"] = "percent_per_year"
    probe_facts[0]["value"] = 31.025
    probe_path = metrics_path.with_name("metrics-facts-probe-unit.json")
    _write_json(probe_path, {**payload, "facts": probe_facts})
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.unit.*canonical_unit"):
        adapt_metric_facts(probe_path, returns_path, doc_root)


class _RecordRowLinks(HTMLParser):
    """Collect hrefs grouped by record_id from rendered record-list table rows."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links_by_record: dict[str, list[str]] = {}
        self._in_record_row = False
        self._in_row_header = False
        self._current_record_id: str | None = None
        self._header_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "tr" and attr_map.get("class") == "record-row":
            self._in_record_row = True
            self._current_record_id = None
            return
        if not self._in_record_row:
            return
        if tag == "th" and attr_map.get("scope") == "row":
            self._in_row_header = True
            self._header_parts = []
        elif tag == "a" and self._current_record_id is not None:
            href = attr_map.get("href")
            if href is not None:
                self.links_by_record[self._current_record_id].append(href)

    def handle_data(self, data: str) -> None:
        if self._in_row_header:
            self._header_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "th" and self._in_row_header:
            record_id = "".join(self._header_parts).strip()
            self._current_record_id = record_id
            self.links_by_record.setdefault(record_id, [])
            self._in_row_header = False
        elif tag == "tr" and self._in_record_row:
            self._in_record_row = False
            self._current_record_id = None


def _write_json(path: Path, payload: dict[str, Any]) -> bytes:
    raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _build_fixture(
    tmp_path: Path,
    *,
    second_locator: dict[str, Any] | None = None,
    fact_refs_override: list[str] | None = None,
    returns_frequency: str = "M",
    metrics_frequency: str | None = "M",
) -> tuple[Path, Path, Path, Path, Path]:
    """Build two PDFs, a returns fact-set/v1 file, and a metrics fact-set/v1 file."""
    doc_root = tmp_path / "mirror"
    blobs_dir = doc_root / "blobs"
    blobs_dir.mkdir(parents=True)

    first_pdf = blobs_dir / "jan_2024_letter.pdf"
    second_pdf = blobs_dir / "feb_2024_letter.pdf"
    first_bytes = b"%PDF-1.4\n% synthetic january report\n"
    second_bytes = b"%PDF-1.4\n% synthetic february report\n"
    first_pdf.write_bytes(first_bytes)
    second_pdf.write_bytes(second_bytes)

    first_sha = hashlib.sha256(first_bytes).hexdigest()
    second_sha = hashlib.sha256(second_bytes).hexdigest()

    r1 = 0.02
    r2 = -0.01
    returns_payload: dict[str, Any] = {
        "schema_version": "fact-set/v1",
        "producer": "stranske/Inv-Man-Intake",
        "dictionary_version": "1",
        "facts": [
            {
                "schema_version": "tracked-variable/v1",
                "variable_id": "var:ret-2024-01",
                "ontology_key": "perf.period_return",
                "document_id": f"document:{first_sha}",
                "entity_ref": "fund:alpha_growth",
                "period_end": "2024-01-31",
                "frequency": returns_frequency,
                "value": r1,
                "unit": "ratio_per_period",
                "return_basis": "net",
                "currency": "USD",
                "evidence": {
                    "schema_version": "evidence-object/v1",
                    "evidence_id": "ev:ret-2024-01",
                    "fact_ref": "var:ret-2024-01",
                    "source_id": first_sha,
                    "method": "table",
                    "excerpt": "January 2024 net return: 2.00%",
                    "locator": {"page": 0},
                },
                "provenance": {
                    "document": {"source_id": first_sha, "locator": {"page": 0}},
                    "mirror": {"blob_path": "blobs/jan_2024_letter.pdf"},
                },
            },
            {
                "schema_version": "tracked-variable/v1",
                "variable_id": "var:ret-2024-02",
                "ontology_key": "perf.period_return",
                "document_id": f"document:{second_sha}",
                "entity_ref": "fund:alpha_growth",
                "period_end": "2024-02-29",
                "frequency": returns_frequency,
                "value": r2,
                "unit": "ratio_per_period",
                "return_basis": "net",
                "currency": "USD",
                "evidence": {
                    "schema_version": "evidence-object/v1",
                    "evidence_id": "ev:ret-2024-02",
                    "fact_ref": "var:ret-2024-02",
                    "source_id": second_sha,
                    "method": "table",
                    "excerpt": "February 2024 net return: -1.00%",
                    "locator": second_locator if second_locator is not None else {"page": 5},
                },
                "provenance": {
                    "document": {"source_id": second_sha, "locator": {"page": 5}},
                    "mirror": {"blob_path": "blobs/feb_2024_letter.pdf"},
                },
            },
        ],
    }

    returns_path = tmp_path / "returns.json"
    returns_raw = _write_json(returns_path, returns_payload)
    returns_sha = hashlib.sha256(returns_raw).hexdigest()

    # Compute the three window metrics from the two monthly returns.
    annual_return = ((1.0 + r1) * (1.0 + r2)) ** (12 / 2) - 1.0
    annual_vol = statistics.stdev([r1, r2]) * math.sqrt(12)
    max_drawdown = -r2  # Peak 1.02 to trough 1.02 * 0.99 gives 1.00% drawdown.

    fact_refs = (
        fact_refs_override
        if fact_refs_override is not None
        else ["var:ret-2024-01", "var:ret-2024-02"]
    )

    def _metric_fact(
        variable_id: str, ontology_key: str, value: float, unit: str
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": "tracked-variable/v1",
            "variable_id": variable_id,
            "ontology_key": ontology_key,
            "document_id": f"document:{returns_sha}",
            "entity_ref": "fund:alpha_growth",
            "window_start": "2024-01-31",
            "window_end": "2024-02-29",
            "value": value,
            "unit": unit,
            "evidence": {
                "schema_version": "evidence-object/v1",
                "evidence_id": f"ev:{variable_id}",
                "fact_ref": variable_id,
                "source_id": returns_sha,
                "method": "computed",
                "excerpt": f"Computed from {len(fact_refs)} monthly returns",
                "locator": {"fact_refs": list(fact_refs)},
            },
            "provenance": {
                "document": {"source_id": returns_sha},
                "mirror": {},
            },
        }
        if metrics_frequency is not None:
            payload["frequency"] = metrics_frequency
        payload["return_basis"] = "net"
        payload["currency"] = "USD"
        return payload

    metrics_payload: dict[str, Any] = {
        "schema_version": "fact-set/v1",
        "producer": "stranske/Trend_Model_Project",
        "dictionary_version": "1",
        "facts": [
            _metric_fact(
                "var:metric-annual-return", "perf.annual_return", annual_return, "ratio_per_year"
            ),
            _metric_fact(
                "var:metric-annual-volatility",
                "perf.annual_volatility",
                annual_vol,
                "ratio_per_year",
            ),
            _metric_fact("var:metric-max-drawdown", "perf.max_drawdown", max_drawdown, "ratio"),
        ],
    }

    metrics_path = tmp_path / "metrics.json"
    _write_json(metrics_path, metrics_payload)
    return metrics_path, returns_path, doc_root, first_pdf, second_pdf


def test_each_metric_links_to_every_input_page(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, first_pdf, second_pdf = _build_fixture(tmp_path)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert len(store.records) == 3
    assert all(record.section == "Return statistics" for record in store.records)
    assert all(record.period == "2024-01-31 to 2024-02-29" for record in store.records)
    assert [record.text for record in store.records] == [
        "Annual return, 2024-01-31 to 2024-02-29, net of fees, USD: 6.03% (2 monthly returns)",
        "Annual volatility, 2024-01-31 to 2024-02-29, net of fees, USD: 7.35% (2 monthly returns)",
        "Maximum drawdown, 2024-01-31 to 2024-02-29, net of fees, USD: 1.00% (2 monthly returns)",
    ]

    html = render_html(
        store,
        RenderSpec(
            title="Return statistics",
            document_url_template="file://{path}#page={page}",
        ),
    )
    for record in store.records:
        assert record.text in html
    parser = _RecordRowLinks()
    parser.feed(html)

    expected_first = f"{first_pdf.resolve().as_uri()}#page=1"
    expected_second = f"{second_pdf.resolve().as_uri()}#page=6"
    assert set(parser.links_by_record) == {record.record_id for record in store.records}
    for record in store.records:
        hrefs = parser.links_by_record[record.record_id]
        assert expected_first in hrefs
        assert expected_second in hrefs
        assert any(href.endswith(f"/{first_pdf.name}#page=1") for href in hrefs)
        assert any(href.endswith(f"/{second_pdf.name}#page=6") for href in hrefs)


def test_mismatched_returns_file_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)

    # Change one byte while keeping valid JSON so the digest check fails.
    original = returns_path.read_bytes()
    assert b"January" in original
    mutated = original.replace(b"January", b"january", 1)
    assert len(mutated) == len(original)
    assert mutated != original
    returns_path.write_bytes(mutated)

    with pytest.raises(StoreValidationError, match="does not match returns file digest"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_unknown_fact_ref_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path,
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )

    with pytest.raises(StoreValidationError, match="unknown variable_id"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_unknown_plural_fact_refs_stays_distinct_from_singular_fact_ref(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path,
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert "evidence.locator.fact_refs[1]" in message
    assert "unknown variable_id" in message
    assert "var:ret-missing" in message
    assert "evidence.fact_ref" not in message


def test_mismatched_singular_metric_fact_ref_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    next_id = metrics_payload["facts"][1]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["fact_ref"] = next_id
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.fact_ref" in message
    assert "variable_id" in message
    assert "locator.fact_refs" not in message
    assert "unknown variable_id" not in message


def test_metric_evidence_entity_ref_mismatch_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["entity_ref"] = "fund:other_entity"
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.entity_ref" in message
    assert "entity_ref" in message


def test_metric_evidence_document_ref_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["document_ref"] = {"sha256": "e" * 64}
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.document_ref.sha256" in message
    assert "evidence.source_id" in message


def test_return_evidence_entity_ref_mismatch_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["evidence"]["entity_ref"] = "fund:other_entity"
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.entity_ref" in message
    assert "entity_ref" in message


def test_return_evidence_document_ref_sha256_mismatch_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    wrong_sha = returns_payload["facts"][1]["evidence"]["source_id"]
    returns_payload["facts"][0]["evidence"]["document_ref"] = {"sha256": wrong_sha}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.document_ref.sha256" in message
    assert "evidence.source_id" in message


def test_optional_metric_and_return_identity_fields_may_match(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    for fact in returns_payload["facts"]:
        fact["evidence"]["entity_ref"] = fact["entity_ref"]
        fact["evidence"]["document_ref"] = {"sha256": fact["evidence"]["source_id"]}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    returns_sha = metrics_payload["facts"][0]["evidence"]["source_id"]
    for fact in metrics_payload["facts"]:
        fact["evidence"]["entity_ref"] = fact["entity_ref"]
        fact["evidence"]["document_ref"] = {"sha256": returns_sha}
    _write_json(metrics_path, metrics_payload)

    adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_render_metrics_identity_mismatch_preserves_prior_output_with_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    output_path = tmp_path / "metrics.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
    ]
    assert render_metrics_main(argv) == 0
    prior_bytes = output_path.read_bytes()

    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["evidence"]["entity_ref"] = "fund:wrong_entity"
    _write_json(metrics_path, metrics_payload)

    assert render_metrics_main([*argv, "--force"]) == 2
    assert "render-metrics:" in capsys.readouterr().err
    assert output_path.read_bytes() == prior_bytes


def test_singular_binding_checks_run_before_plural_fact_refs(tmp_path: Path) -> None:
    # Mismatched singular evidence.fact_ref fails before plural locator.fact_refs resolution.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path / "fact-ref-first",
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["fact_ref"] = metrics_payload["facts"][1]["variable_id"]
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.fact_ref" in message
    assert "unknown variable_id" not in message

    # Zeroed evidence.source_id also fails before plural locator.fact_refs resolution.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path / "source-id-first",
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["source_id"] = "0" * 64
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.source_id" in message
    assert "unknown variable_id" not in message

    # Zeroed provenance.document.source_id also fails before plural locator.fact_refs resolution.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path / "prov-source-id-first",
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["provenance"]["document"]["source_id"] = "0" * 64
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "provenance.document.source_id" in message
    assert "unknown variable_id" not in message


def test_optional_provenance_subfields_may_be_omitted_and_invalid_types_are_refused(
    tmp_path: Path,
) -> None:
    # Metric fact without provenance and return facts without optional provenance subfields succeed.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "optional-omitted")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["document"].pop("source_id")
    returns_payload["facts"][0]["provenance"]["document"].pop("locator")
    returns_payload["facts"][1]["provenance"]["document"]["locator"].pop("page")
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0].pop("provenance")
    metrics_payload["facts"][1]["provenance"].pop("document")
    metrics_payload["facts"][2]["provenance"]["document"].pop("source_id")
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert len(store.records) == 3

    # Boolean provenance.document.locator.page is rejected as non-integer.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "bool-prov-page")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = False
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match=r"provenance\.document\.locator\.page"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_zeroed_metric_source_digest_is_refused(tmp_path: Path) -> None:
    # Zeroed evidence.source_id with a valid outer document_id digest.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "evidence-source")
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["evidence"]["source_id"] = "0" * 64
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "evidence.source_id" in message
    assert "document_id" in message

    # Zeroed provenance.document.source_id with a valid outer document_id digest.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "prov-source")
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    first_id = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][0]["provenance"]["document"]["source_id"] = "0" * 64
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert first_id in message
    assert "provenance.document.source_id" in message
    assert "document_id" in message


def test_spreadsheet_evidence_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path,
        second_locator={"sheet": "Monthly Returns", "row": 4},
    )

    with pytest.raises(StoreValidationError, match=r"locator\.page"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_render_metrics_command_writes_html(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, first_pdf, second_pdf = _build_fixture(tmp_path)
    output_path = tmp_path / "return-statistics.html"

    exit_code = render_metrics_main(
        [
            "--metrics",
            str(metrics_path),
            "--returns",
            str(returns_path),
            "--document-root",
            str(doc_root),
            "--out",
            str(output_path),
        ]
    )

    assert exit_code == 0
    assert output_path.is_file()
    html = output_path.read_text(encoding="utf-8")
    assert "<title>Return statistics</title>" in html
    assert f"{first_pdf.resolve().as_uri()}#page=1" in html
    assert f"{second_pdf.resolve().as_uri()}#page=6" in html


def test_non_fact_set_and_unsupported_metric_key_are_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)

    bad_schema = json.loads(metrics_path.read_text(encoding="utf-8"))
    bad_schema["schema_version"] = "render-store/v1"
    _write_json(metrics_path, bad_schema)
    with pytest.raises(StoreValidationError, match="fact-set/v1"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "case2")
    bad_key = json.loads(metrics_path.read_text(encoding="utf-8"))
    bad_key["facts"][0]["ontology_key"] = "fees.management_fee_rate"
    _write_json(metrics_path, bad_key)
    with pytest.raises(StoreValidationError, match="ontology_key"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_render_metrics_command_reports_errors_and_honors_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    output_path = tmp_path / "out.html"

    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
        "--title",
        "Fund metrics",
    ]
    assert render_metrics_main(argv) == 0
    assert "<title>Fund metrics</title>" in output_path.read_text(encoding="utf-8")

    # Refuses to overwrite without --force.
    assert render_metrics_main(argv) == 2
    assert "render-metrics:" in capsys.readouterr().err

    # Overwrites when --force is passed.
    assert render_metrics_main([*argv, "--force"]) == 0


def test_non_monthly_returns_use_frequency_neutral_label(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path,
        returns_frequency="D",
        metrics_frequency="D",
    )

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert [record.text for record in store.records] == [
        "Annual return, 2024-01-31 to 2024-02-29, net of fees, USD: 6.03% (2 returns)",
        "Annual volatility, 2024-01-31 to 2024-02-29, net of fees, USD: 7.35% (2 returns)",
        "Maximum drawdown, 2024-01-31 to 2024-02-29, net of fees, USD: 1.00% (2 returns)",
    ]


def _rewrite_returns_and_resign_metrics(
    returns_path: Path, metrics_path: Path, returns_payload: dict[str, Any]
) -> None:
    returns_raw = _write_json(returns_path, returns_payload)
    returns_sha = hashlib.sha256(returns_raw).hexdigest()
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    for fact in metrics_payload["facts"]:
        fact["document_id"] = f"document:{returns_sha}"
        fact["evidence"]["source_id"] = returns_sha
        fact["provenance"]["document"]["source_id"] = returns_sha
    _write_json(metrics_path, metrics_payload)


@pytest.mark.parametrize(
    "bad_value_json",
    ["null", "true", "false", "NaN", "Infinity", "-Infinity", "1" + "0" * 400],
)
def test_invalid_metric_numeric_values_are_refused(tmp_path: Path, bad_value_json: str) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["value"] = "__BAD_VALUE__"
    raw = json.dumps(metrics_payload, indent=2).replace('"__BAD_VALUE__"', bad_value_json, 1)
    metrics_path.write_text(raw + "\n", encoding="utf-8")

    with pytest.raises(StoreValidationError):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


@pytest.mark.parametrize(
    ("fact_index", "mutate", "match"),
    [
        (
            0,
            lambda fact: fact.update({"unit": "percent_per_year", "value": 31.025}),
            r"metrics\.facts\[0\]\.unit.*perf\.annual_return.*canonical_unit",
        ),
        (
            0,
            lambda fact: fact.update({"unit": "percent", "value": 31.025}),
            r"metrics\.facts\[0\]\.unit.*perf\.annual_return.*canonical_unit",
        ),
        (
            0,
            lambda fact: fact.pop("unit"),
            r"metrics\.facts\[0\]\.unit.*perf\.annual_return.*canonical_unit",
        ),
        (
            0,
            lambda fact: fact.update({"unit": ""}),
            r"metrics\.facts\[0\]\.unit must be a nonempty string.*perf\.annual_return.*canonical_unit",
        ),
        (
            0,
            lambda fact: fact.update({"unit": "   "}),
            r"metrics\.facts\[0\]\.unit must be a nonempty string.*perf\.annual_return.*canonical_unit",
        ),
        (
            0,
            lambda fact: fact.update({"unit": 123}),
            r"metrics\.facts\[0\]\.unit must be a nonempty string.*perf\.annual_return.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.pop("unit"),
            r"metrics\.facts\[1\]\.unit.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"unit": ""}),
            r"metrics\.facts\[1\]\.unit must be a nonempty string.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"unit": "   "}),
            r"metrics\.facts\[1\]\.unit must be a nonempty string.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"unit": 123}),
            r"metrics\.facts\[1\]\.unit must be a nonempty string.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"unit": "ratio"}),
            r"metrics\.facts\[1\]\.unit.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"unit": "percent_per_year", "value": 13.4142}),
            r"metrics\.facts\[1\]\.unit.*perf\.annual_volatility.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"value": -0.13414272927811563}),
            r"metrics\.facts\[1\]\.value.*perf\.annual_volatility.*non_negative",
        ),
        (
            2,
            lambda fact: fact.update({"value": -0.05702152000000005}),
            r"metrics\.facts\[2\]\.value.*perf\.max_drawdown.*non_negative",
        ),
        (
            2,
            lambda fact: fact.update({"value": -0.1}),
            r"metrics\.facts\[2\]\.value.*perf\.max_drawdown.*non_negative",
        ),
        (
            2,
            lambda fact: fact.update({"unit": "percent"}),
            r"metrics\.facts\[2\]\.unit.*perf\.max_drawdown.*canonical_unit",
        ),
        (
            2,
            lambda fact: fact.update({"unit": "ratio_per_year"}),
            r"metrics\.facts\[2\]\.unit.*perf\.max_drawdown.*canonical_unit",
        ),
    ],
)
def test_invalid_metric_unit_or_sign_are_refused(
    tmp_path: Path,
    fact_index: int,
    mutate: Any,
    match: str,
) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    mutate(metrics_payload["facts"][fact_index])
    _write_json(metrics_path, metrics_payload)

    with pytest.raises(StoreValidationError, match=match):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_negative_annual_return_and_zero_dispersion_remain_valid(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["value"] = -0.05
    metrics_payload["facts"][1]["value"] = 0.0
    metrics_payload["facts"][2]["value"] = 0.0
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert [record.text for record in store.records] == [
        "Annual return, 2024-01-31 to 2024-02-29, net of fees, USD: -5.00% (2 monthly returns)",
        "Annual volatility, 2024-01-31 to 2024-02-29, net of fees, USD: 0.00% (2 monthly returns)",
        "Maximum drawdown, 2024-01-31 to 2024-02-29, net of fees, USD: 0.00% (2 monthly returns)",
    ]
    _probe_metric_unit_validation(metrics_path, returns_path, doc_root)


def test_metric_text_names_basis_currency_and_window(tmp_path: Path) -> None:
    """Pinned C Fund 1-year window ending 2026-04-30 names basis, currency, and length."""
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert store.records[0].text == (
        "Annual return, 1 year, net of fees, USD: 31.03% (12 monthly returns)"
    )
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    annual_fact = metrics_payload["facts"][0]
    assert annual_fact["entity_ref"] == "fund:tsp_c_fund"
    assert annual_fact["window_end"] == "2026-04-30"
    assert store.records[0].period.endswith(" to 2026-04-30")


def test_deliberate_break_gate_metric_text_must_name_basis_currency_and_window(
    tmp_path: Path,
) -> None:
    """Deliberate-break gate: omitting return_basis from the text must fail acceptance."""
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    expected = "Annual return, 1 year, net of fees, USD: 31.03% (12 monthly returns)"
    without_basis = "Annual return, 1 year, USD: 31.03% (12 monthly returns)"
    assert store.records[0].text == expected
    with pytest.raises(AssertionError):
        assert store.records[0].text == without_basis


def test_metric_fact_without_return_basis_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0].pop("return_basis", None)
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.return_basis"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_fact_non_computed_evidence_method_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["evidence"]["method"] = "extracted"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(
        StoreValidationError,
        match=r"metrics\.facts\[0\]\.evidence\.method must be 'computed'",
    ):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_fact_invalid_return_basis_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["return_basis"] = "after_fees"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.return_basis"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


@pytest.mark.parametrize(
    "bad_basis",
    ["", "   ", 123, True],
)
def test_metric_fact_non_string_return_basis_is_refused(tmp_path: Path, bad_basis: object) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["return_basis"] = bad_basis
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(
        StoreValidationError,
        match=r"metrics\.facts\[0\]\.return_basis must be a nonempty string",
    ):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_text_uses_gross_return_basis_phrase(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["return_basis"] = "gross"
    metrics_payload["facts"][0]["currency"] = "EUR"
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert "gross of fees, EUR:" in store.records[0].text


def test_metric_fact_without_currency_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0].pop("currency", None)
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.currency"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_fact_invalid_currency_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["currency"] = "usd"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.currency"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


@pytest.mark.parametrize(
    ("bad_currency", "match"),
    [
        ("", r"metrics\.facts\[0\]\.currency must be a nonempty string"),
        ("   ", r"metrics\.facts\[0\]\.currency must be a nonempty string"),
        ("USDD", r"metrics\.facts\[0\]\.currency must be a three-letter ISO 4217 currency code"),
        (123, r"metrics\.facts\[0\]\.currency must be a nonempty string"),
    ],
)
def test_metric_fact_invalid_currency_shape_is_refused(
    tmp_path: Path, bad_currency: object, match: str
) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["currency"] = bad_currency
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=match):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_fact_invalid_window_start_date_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["window_start"] = "not-a-date"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match="window_start must be a valid ISO-8601"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_fact_invalid_window_end_date_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["window_end"] = "2026-13-40"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match="window_end must be a valid ISO-8601"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metrics_file_with_no_facts_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"] = []
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match="metrics file contains no facts"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_text_three_year_window_includes_annualised(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    for fact in metrics_payload["facts"]:
        fact["window_start"] = "2023-05-01"
        fact["window_end"] = "2026-04-30"
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    records = store.records
    assert records[0].text.startswith("Annual return, 3 years, annualised, net of fees, USD:")
    assert records[1].text.startswith("Annual volatility, 3 years, annualised, net of fees, USD:")
    assert records[2].text.startswith("Maximum drawdown, 3 years, net of fees, USD:")
    assert "annualised" not in records[2].text


def test_metric_text_non_whole_multi_year_window_is_annualised(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    for fact in metrics_payload["facts"]:
        fact["window_start"] = "2023-05-01"
        fact["window_end"] = "2026-04-29"
    _write_json(metrics_path, metrics_payload)

    records = adapt_metric_facts(metrics_path, returns_path, doc_root).records
    assert records[0].text.startswith(
        "Annual return, 2023-05-01 to 2026-04-29, annualised, net of fees, USD:"
    )
    assert records[1].text.startswith(
        "Annual volatility, 2023-05-01 to 2026-04-29, annualised, net of fees, USD:"
    )
    assert records[2].text.startswith("Maximum drawdown, 2023-05-01 to 2026-04-29, net of fees")
    assert "annualised" not in records[2].text


def test_metric_window_near_max_date_uses_date_range_label(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    for fact in metrics_payload["facts"]:
        fact["window_start"] = "9999-01-01"
        fact["window_end"] = "9999-01-31"
    _write_json(metrics_path, metrics_payload)

    records = adapt_metric_facts(metrics_path, returns_path, doc_root).records
    assert records[0].text.startswith("Annual return, 9999-01-01 to 9999-01-31, net of fees, USD:")
    assert all("annualised" not in record.text for record in records)


def test_metric_window_end_before_start_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["window_start"] = "2026-04-30"
    metrics_payload["facts"][0]["window_end"] = "2025-04-30"
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match="window_end must be on or after window_start"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_metric_text_leap_year_window_labels_one_year(tmp_path: Path) -> None:
    """Feb 29 start dates use the last day of February in the anniversary year."""
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["window_start"] = "2016-02-29"
    metrics_payload["facts"][0]["window_end"] = "2017-02-27"
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert store.records[0].text.startswith("Annual return, 1 year, net of fees, USD:")


def test_issue_233_percent_per_year_probe_fixture_is_refused() -> None:
    """Pinned probe encodes M1R annual return 31.025 in percent_per_year (issue #233)."""
    probe_path = PINNED_TREND_METRICS_DIR / "metrics-facts-probe-unit.json"
    returns_path = PINNED_TREND_METRICS_DIR / "returns-facts.json"
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.unit.*canonical_unit"):
        adapt_metric_facts(probe_path, returns_path, Path("/frtib"))


def test_negative_annual_return_on_pinned_trend_metrics_remains_valid(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["value"] = -0.05
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    texts = [record.text for record in store.records]
    assert texts[0] == "Annual return, 1 year, net of fees, USD: -5.00% (12 monthly returns)"
    assert texts[1] == "Annual volatility, 1 year, net of fees, USD: 13.41% (12 monthly returns)"
    assert texts[2] == "Maximum drawdown, 1 year, net of fees, USD: 5.70% (12 monthly returns)"
    _probe_metric_unit_validation(metrics_path, returns_path, doc_root)


def test_zero_volatility_and_drawdown_on_pinned_trend_metrics_remain_valid(
    tmp_path: Path,
) -> None:
    metrics_path, returns_path, doc_root = _copy_pinned_trend_metrics(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][1]["value"] = 0.0
    metrics_payload["facts"][2]["value"] = 0.0
    _write_json(metrics_path, metrics_payload)

    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    texts = [record.text for record in store.records]
    assert texts == [
        "Annual return, 1 year, net of fees, USD: 31.03% (12 monthly returns)",
        "Annual volatility, 1 year, net of fees, USD: 0.00% (12 monthly returns)",
        "Maximum drawdown, 1 year, net of fees, USD: 0.00% (12 monthly returns)",
    ]
    _probe_metric_unit_validation(metrics_path, returns_path, doc_root)


@pytest.mark.parametrize(
    "bad_blob_path",
    [
        "/etc/passwd",
        "../outside.pdf",
        "C:/outside/letter.pdf",
        r"blobs\jan_2024_letter.pdf",
    ],
)
def test_unsafe_blob_paths_are_refused(tmp_path: Path, bad_blob_path: str) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["mirror"]["blob_path"] = bad_blob_path
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)

    with pytest.raises(StoreValidationError, match="blob_path"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_escaping_symlink_blob_path_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    outside_pdf = tmp_path / "outside.pdf"
    outside_pdf.write_bytes(b"%PDF-1.4\n% outside\n")
    escape_link = doc_root / "blobs" / "escape.pdf"
    escape_link.symlink_to(outside_pdf)

    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["mirror"]["blob_path"] = "blobs/escape.pdf"
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)

    with pytest.raises(StoreValidationError, match="resolves outside document_root"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_duplicate_ids_and_conflicting_metadata_are_refused(tmp_path: Path) -> None:
    # Duplicate variable_id in returns file.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "dup-return-id")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][1]["variable_id"] = returns_payload["facts"][0]["variable_id"]
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match="Duplicate variable_id"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Duplicate fact_refs entry in a metric fact.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path / "dup-fact-ref",
        fact_refs_override=["var:ret-2024-01", "var:ret-2024-01"],
    )
    with pytest.raises(StoreValidationError, match="duplicates variable_id"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Duplicate variable_id across metric records.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "dup-metric-id")
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][1]["variable_id"] = metrics_payload["facts"][0]["variable_id"]
    metrics_payload["facts"][1]["evidence"]["fact_ref"] = metrics_payload["facts"][0]["variable_id"]
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match="Duplicate record_id"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Conflicting blob_path for the same source_id.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "conflict-source-path")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_source_id = returns_payload["facts"][0]["evidence"]["source_id"]
    returns_payload["facts"][1]["document_id"] = f"document:{first_source_id}"
    returns_payload["facts"][1]["evidence"]["source_id"] = first_source_id
    returns_payload["facts"][1]["provenance"]["document"]["source_id"] = first_source_id
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match="conflicting blob_path"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Conflicting document_ref.page vs locator.page.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "conflict-doc-page")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["evidence"]["document_ref"] = {"page": 3}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match="conflicts with document_ref.page"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Conflicting provenance.document.locator.page vs evidence.locator.page.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "conflict-prov-page")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["evidence"]["locator"]["page"] = 8
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.locator.page" in message
    assert "provenance.document.locator.page" in message

    # Conflicting provenance.mirror.page_anchor vs evidence.locator.page.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "conflict-page-anchor")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["evidence"]["locator"]["page"] = 8
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = 8
    returns_payload["facts"][0]["provenance"]["mirror"]["page_anchor"] = "#page=1"
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.locator.page" in message
    assert "provenance.mirror.page_anchor" in message

    # Mismatched singular evidence.fact_ref on a return fact.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "wrong-ret-fact-ref")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["evidence"]["fact_ref"] = returns_payload["facts"][1]["variable_id"]
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.fact_ref" in message
    assert "variable_id" in message

    # Zeroed evidence.source_id on a return fact with unchanged document_id.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "zero-ret-source-id")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["evidence"]["source_id"] = "0" * 64
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.source_id" in message
    assert "document_id" in message

    # Conflicting provenance.document.source_id on a return fact.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "conflict-ret-prov-src")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["provenance"]["document"]["source_id"] = "0" * 64
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "provenance.document.source_id" in message
    assert "evidence.source_id" in message

    # Invalid provenance.document.locator (null) or non-integer page on a return fact.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "null-prov-locator")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["document"]["locator"] = None
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match=r"provenance\.document\.locator"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "bad-prov-page")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = -1
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match=r"provenance\.document\.locator\.page"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Explicit null provenance on a metric fact is rejected rather than silently skipped.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "null-metric-prov")
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["provenance"] = None
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.provenance"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Empty singular evidence.fact_ref or evidence.source_id is rejected before plural fact_refs.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path / "empty-metric-fact-ref",
        fact_refs_override=["var:ret-2024-01", "var:ret-missing"],
    )
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["evidence"]["fact_ref"] = ""
    _write_json(metrics_path, metrics_payload)
    with pytest.raises(StoreValidationError, match=r"evidence\.fact_ref must be a nonempty string"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "empty-page-anchor")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["provenance"]["mirror"]["page_anchor"] = ""
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match=r"provenance\.mirror\.page_anchor"):
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    # Altering provenance.document.locator.page while leaving evidence.locator.page unchanged fails.
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "altered-prov-page-only")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    first_ret_id = returns_payload["facts"][0]["variable_id"]
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = 4
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)
    message = str(exc_info.value)
    assert first_ret_id in message
    assert "evidence.locator.page=0" in message
    assert "provenance.document.locator.page=4" in message


@pytest.mark.parametrize(
    ("document_page", "match"),
    [
        (9.0, "conflicts with document_ref.page"),
        (True, r"document_ref\.page must be a nonnegative integer"),
        ("3", r"document_ref\.page must be a nonnegative integer"),
        (-1, r"document_ref\.page must be a nonnegative integer"),
        (1.5, r"document_ref\.page must be a nonnegative integer"),
    ],
)
def test_cited_return_document_ref_page_validation(
    tmp_path: Path, document_page: object, match: str
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "doc-ref-page")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["evidence"]["locator"]["page"] = 2
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = 2
    returns_payload["facts"][0]["evidence"]["document_ref"] = {"page": document_page}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    with pytest.raises(StoreValidationError, match=match):
        adapt_metric_facts(metrics_path, returns_path, doc_root)


def test_cited_return_matching_integral_document_ref_page_is_accepted(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "doc-ref-match")
    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["evidence"]["document_ref"] = {"page": 0.0}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)
    store = adapt_metric_facts(metrics_path, returns_path, doc_root)
    assert store.records[0].evidence[0].page == 1


def test_render_metrics_document_ref_page_conflict_preserves_output_with_force(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path / "metrics-doc-page")
    output_path = tmp_path / "metrics.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
    ]
    assert render_metrics_main(argv) == 0
    prior_bytes = output_path.read_bytes()

    returns_payload = json.loads(returns_path.read_text(encoding="utf-8"))
    returns_payload["facts"][0]["evidence"]["locator"]["page"] = 2
    returns_payload["facts"][0]["provenance"]["document"]["locator"]["page"] = 2
    returns_payload["facts"][0]["evidence"]["document_ref"] = {"page": 9.0}
    _rewrite_returns_and_resign_metrics(returns_path, metrics_path, returns_payload)

    assert render_metrics_main([*argv, "--force"]) == 2
    error = capsys.readouterr().err
    assert "render-metrics:" in error
    assert "document_ref.page=9.0" in error
    assert output_path.read_bytes() == prior_bytes


def test_source_file_with_other_bytes_is_refused(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, first_pdf, second_pdf = _build_fixture(tmp_path)
    first_pdf.write_bytes(second_pdf.read_bytes())
    first_sha = hashlib.sha256(b"%PDF-1.4\n% synthetic january report\n").hexdigest()
    second_sha = hashlib.sha256(second_pdf.read_bytes()).hexdigest()

    with pytest.raises(StoreValidationError) as exc_info:
        adapt_metric_facts(metrics_path, returns_path, doc_root)

    message = str(exc_info.value)
    assert "var:ret-2024-01" in message
    assert str(first_pdf.resolve()) in message or "jan_2024_letter.pdf" in message
    assert first_sha in message
    assert second_sha in message


def test_source_disappears_before_digest_read_continues_rendering(tmp_path: Path) -> None:
    metrics_path, returns_path, doc_root, first_pdf, _second_pdf = _build_fixture(tmp_path)
    real_is_file = Path.is_file
    first_pdf_resolved = first_pdf.resolve()

    def is_file_then_remove(self: Path) -> bool:
        if real_is_file(self) and self.resolve() == first_pdf_resolved:
            first_pdf.unlink()
            return True
        return real_is_file(self)

    with patch.object(Path, "is_file", is_file_then_remove):
        store = adapt_metric_facts(metrics_path, returns_path, doc_root)

    first_sha = hashlib.sha256(b"%PDF-1.4\n% synthetic january report\n").hexdigest()
    assert any(doc.stable_id == first_sha for doc in store.documents)
    assert not first_pdf.is_file()


def test_missing_source_file_is_reported(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, first_pdf, _second_pdf = _build_fixture(tmp_path)
    first_sha = hashlib.sha256(b"%PDF-1.4\n% synthetic january report\n").hexdigest()
    first_pdf.unlink()
    output_path = tmp_path / "return-statistics.html"

    exit_code = render_metrics_main(
        [
            "--metrics",
            str(metrics_path),
            "--returns",
            str(returns_path),
            "--document-root",
            str(doc_root),
            "--out",
            str(output_path),
        ]
    )

    assert exit_code == 0
    assert output_path.is_file()
    err = capsys.readouterr().err
    assert "1 source document(s) checked, 1 missing" in err
    assert "missing cited source file(s) (1)" in err
    assert err.count(first_sha) == 1


def test_render_metrics_counts_only_cited_returns(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(
        tmp_path, fact_refs_override=["var:ret-2024-01"]
    )
    output_path = tmp_path / "single-cite.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
    ]

    assert render_metrics_main(argv) == 0
    err = capsys.readouterr().err
    assert "1 source document(s) checked, 0 missing" in err
    assert "missing cited source" not in err


@pytest.mark.parametrize("existing_output", [False, True])
@pytest.mark.parametrize("force", [False, True])
def test_render_metrics_strict_missing_cited_preserves_output(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    existing_output: bool,
    force: bool,
) -> None:
    metrics_path, returns_path, doc_root, first_pdf, _second_pdf = _build_fixture(tmp_path)
    first_pdf.unlink()
    output_path = tmp_path / "strict-metrics.html"
    preserved = b"reviewed metrics html"
    if existing_output:
        output_path.write_bytes(preserved)
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
        "--strict",
    ]
    if force:
        argv.append("--force")

    assert render_metrics_main(argv) == 2
    err = capsys.readouterr().err
    assert "strict mode rejects missing cited source files" in err
    assert output_path.read_bytes() == preserved if existing_output else not output_path.exists()


def test_render_metrics_strict_passes_when_cited_mirrors_are_complete(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    output_path = tmp_path / "complete-metrics.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
        "--strict",
    ]

    assert render_metrics_main(argv) == 0
    err = capsys.readouterr().err
    assert "2 source document(s) checked, 0 missing" in err
    assert "missing cited source" not in err
    assert output_path.is_file()


def test_deliberate_break_strict_missing_cited_metrics_must_fail_then_restore(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deliberate-break gate: skipping strict refusal must publish metrics HTML with dead links."""
    import deliverable_render.cli.render_metrics as render_metrics_cli

    def noop_refuse(_store, *, strict: bool) -> None:
        return None

    metrics_path, returns_path, doc_root, first_pdf, _second_pdf = _build_fixture(tmp_path)
    first_pdf.unlink()
    output_path = tmp_path / "strict-metrics.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(doc_root),
        "--out",
        str(output_path),
        "--strict",
    ]

    monkeypatch.setattr(render_metrics_cli, "refuse_strict_missing_cited_sources", noop_refuse)
    assert render_metrics_main(argv) == 0
    assert output_path.is_file()
    capsys.readouterr()

    monkeypatch.undo()
    output_path.unlink(missing_ok=True)
    assert render_metrics_main(argv) == 2
    err = capsys.readouterr().err
    assert "strict mode rejects missing cited source files" in err
    assert not output_path.exists()


def test_render_metrics_cli_validation_failure_publishes_no_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    metrics_path, returns_path, doc_root, _, _ = _build_fixture(tmp_path)
    metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))
    metrics_payload["facts"][0]["value"] = "__OVERFLOW__"
    raw = json.dumps(metrics_payload, indent=2).replace('"__OVERFLOW__"', "1" + "0" * 400, 1)
    metrics_path.write_text(raw + "\n", encoding="utf-8")

    output_path = tmp_path / "should-not-exist.html"
    exit_code = render_metrics_main(
        [
            "--metrics",
            str(metrics_path),
            "--returns",
            str(returns_path),
            "--document-root",
            str(doc_root),
            "--out",
            str(output_path),
        ]
    )

    assert exit_code == 2
    assert "render-metrics:" in capsys.readouterr().err
    assert not output_path.exists()
