"""Join test: render Trend_Model_Project's metrics of Inv-Man-Intake's real FRTIB returns.

The committed folder holds two upstream outputs, pinned in its ``PINS.json``:
Inv-Man-Intake reads the C Fund monthly return from twelve public FRTIB Investment
Program Reviews, and Trend_Model_Project computes annual return, annual volatility and
maximum drawdown from those twelve facts. No PDFs are needed: links are built from the
returns file's mirror paths under a fixed document root.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from deliverable_render.cli.render_metrics import main as render_metrics_main
from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store import StoreValidationError
from deliverable_render.store.metric_facts import adapt_metric_facts

UPSTREAM_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "upstream"
FIXTURE_DIR = UPSTREAM_DIR / "trend-metrics-real-documents"
RETURNS_PATH = FIXTURE_DIR / "returns-facts.json"
METRICS_PATH = FIXTURE_DIR / "metrics-facts.json"
PINS_PATH = FIXTURE_DIR / "PINS.json"
JOINS_PATH = Path(__file__).resolve().parents[2] / "interop" / "joins.json"
DOCUMENT_ROOT = Path("/frtib")

EXPECTED_TEXTS = [
    "Annual return, 1 year, net of fees, USD: 31.03% (12 monthly returns)",
    "Annual volatility, 1 year, net of fees, USD: 13.41% (12 monthly returns)",
    "Maximum drawdown, 1 year, net of fees, USD: 5.70% (12 monthly returns)",
]
APRIL_LINK_SUFFIX = "/source/frtib-ipr-2026-04.pdf#page=6"
SEPTEMBER_LINK_SUFFIX = "/source/frtib-ipr-2025-09.pdf#page=1"

_NONEMPTY_UNIT_DIAGNOSTICS = (
    "must be a nonempty string",
    "canonical_unit",
)


def _probe_metric_unit_validation(
    metrics_path: Path,
    returns_path: Path,
    doc_root: Path,
    probe_path: Path | None = None,
) -> None:
    payload = _load(metrics_path)
    probe_facts = [dict(fact) for fact in payload["facts"]]
    probe_facts[0]["unit"] = "percent_per_year"
    probe_facts[0]["value"] = 31.025
    if probe_path is None:
        probe_path = metrics_path.with_name("metrics-facts-probe-unit.json")
    _write_json(probe_path, {**payload, "facts": probe_facts})
    with pytest.raises(StoreValidationError, match=r"metrics\.facts\[0\]\.unit.*canonical_unit"):
        adapt_metric_facts(probe_path, returns_path, doc_root)


class _RecordRowLinks(HTMLParser):
    """Collect rendered record-row cells and hrefs grouped by record ID."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links_by_record: dict[str, list[str]] = {}
        self.row_cells: list[list[str]] = []
        self._in_record_row = False
        self._in_row_header = False
        self._cell_parts: list[str] | None = None
        self._current_record_id: str | None = None
        self._header_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "tr" and attr_map.get("class") == "record-row":
            self._in_record_row = True
            self._current_record_id = None
            self.row_cells.append([])
            return
        if not self._in_record_row:
            return
        if tag == "th" and attr_map.get("scope") == "row":
            self._in_row_header = True
            self._header_parts = []
        elif tag == "td":
            self._cell_parts = []
        elif tag == "a" and self._current_record_id is not None:
            href = attr_map.get("href")
            if href is not None:
                self.links_by_record[self._current_record_id].append(href)

    def handle_data(self, data: str) -> None:
        if self._in_row_header:
            self._header_parts.append(data)
        if self._cell_parts is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "th" and self._in_row_header:
            record_id = "".join(self._header_parts).strip()
            self._current_record_id = record_id
            self.links_by_record.setdefault(record_id, [])
            self._in_row_header = False
        elif tag == "td" and self._cell_parts is not None:
            self.row_cells[-1].append("".join(self._cell_parts).strip())
            self._cell_parts = None
        elif tag == "tr" and self._in_record_row:
            self._in_record_row = False
            self._current_record_id = None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _assert_m1r_golden_metrics_and_twelve_links(html: str, record_ids: set[str]) -> None:
    """Pin M1R join output: 31.03% annual return and twelve source links per metric."""
    for text in EXPECTED_TEXTS:
        assert text in html

    parser = _RecordRowLinks()
    parser.feed(html)
    assert set(parser.links_by_record) == record_ids
    assert len(parser.row_cells) == len(record_ids)
    for cells in parser.row_cells:
        assert cells[:2] == ["fund:tsp_c_fund", "2025-05-01 to 2026-04-30"]

    expected_other_months = {
        f"frtib-ipr-{month}.pdf"
        for month in [
            "2025-05",
            "2025-06",
            "2025-07",
            "2025-08",
            "2025-09",
            "2025-10",
            "2025-11",
            "2025-12",
            "2026-01",
            "2026-02",
            "2026-03",
        ]
    }
    for record_id in record_ids:
        hrefs = parser.links_by_record[record_id]
        assert len(hrefs) == 12
        april = [href for href in hrefs if href.endswith(APRIL_LINK_SUFFIX)]
        assert len(april) == 1
        september = [href for href in hrefs if href.endswith(SEPTEMBER_LINK_SUFFIX)]
        assert len(september) == 1
        others = [href for href in hrefs if not href.endswith(APRIL_LINK_SUFFIX)]
        assert len(others) == 11
        other_files: set[str] = set()
        for href in others:
            assert "/source/frtib-ipr-" in href
            assert href.endswith(".pdf#page=1")
            other_files.add(href.rsplit("/", 1)[1].removesuffix("#page=1"))
        assert other_files == expected_other_months


def _render_metrics_argv(
    metrics_path: Path,
    returns_path: Path,
    output_path: Path,
) -> list[str]:
    return [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(DOCUMENT_ROOT),
        "--out",
        str(output_path),
        "--title",
        "Return statistics",
    ]


def test_real_document_metrics_cli_m1r_join_golden_output(tmp_path: Path) -> None:
    """Unchanged pinned inputs through render-metrics must match the M1R join contract."""
    work = tmp_path / "work"
    shutil.copytree(FIXTURE_DIR, work)
    metrics_path = work / "metrics-facts.json"
    returns_path = work / "returns-facts.json"
    output_path = tmp_path / "return-statistics.html"

    store = adapt_metric_facts(metrics_path, returns_path, DOCUMENT_ROOT)
    record_ids = {record.record_id for record in store.records}

    assert render_metrics_main(_render_metrics_argv(metrics_path, returns_path, output_path)) == 0
    _assert_m1r_golden_metrics_and_twelve_links(
        output_path.read_text(encoding="utf-8"),
        record_ids,
    )
    _probe_metric_unit_validation(metrics_path, returns_path, DOCUMENT_ROOT)


def test_real_document_metrics_cli_accepts_negative_annual_return(tmp_path: Path) -> None:
    work = tmp_path / "work"
    shutil.copytree(FIXTURE_DIR, work)
    metrics_path = work / "metrics-facts.json"
    returns_path = work / "returns-facts.json"
    output_path = tmp_path / "return-statistics.html"
    argv = _render_metrics_argv(metrics_path, returns_path, output_path)

    metrics_payload = _load(metrics_path)
    metrics_payload["facts"][0]["value"] = -0.05
    _write_json(metrics_path, metrics_payload)

    assert render_metrics_main(argv) == 0
    html = output_path.read_text(encoding="utf-8")
    assert "Annual return, 1 year, net of fees, USD: -5.00% (12 monthly returns)" in html
    assert "Annual volatility, 1 year, net of fees, USD: 13.41% (12 monthly returns)" in html
    _probe_metric_unit_validation(metrics_path, returns_path, DOCUMENT_ROOT)


def test_real_document_metrics_cli_accepts_zero_volatility_and_drawdown(
    tmp_path: Path,
) -> None:
    work = tmp_path / "work"
    shutil.copytree(FIXTURE_DIR, work)
    metrics_path = work / "metrics-facts.json"
    returns_path = work / "returns-facts.json"
    output_path = tmp_path / "return-statistics.html"
    argv = _render_metrics_argv(metrics_path, returns_path, output_path)

    metrics_payload = _load(metrics_path)
    metrics_payload["facts"][1]["value"] = 0.0
    metrics_payload["facts"][2]["value"] = 0.0
    _write_json(metrics_path, metrics_payload)

    assert render_metrics_main(argv) == 0
    html = output_path.read_text(encoding="utf-8")
    assert "Annual return, 1 year, net of fees, USD: 31.03% (12 monthly returns)" in html
    assert "Annual volatility, 1 year, net of fees, USD: 0.00% (12 monthly returns)" in html
    assert "Maximum drawdown, 1 year, net of fees, USD: 0.00% (12 monthly returns)" in html
    _probe_metric_unit_validation(metrics_path, returns_path, DOCUMENT_ROOT)


def test_real_document_metrics_cli_accepts_negative_return_with_zero_dispersion(
    tmp_path: Path,
) -> None:
    """CLI must accept negative annual return together with zero vol and drawdown."""
    work = tmp_path / "work"
    shutil.copytree(FIXTURE_DIR, work)
    metrics_path = work / "metrics-facts.json"
    returns_path = work / "returns-facts.json"
    output_path = tmp_path / "return-statistics.html"
    argv = _render_metrics_argv(metrics_path, returns_path, output_path)

    metrics_payload = _load(metrics_path)
    metrics_payload["facts"][0]["value"] = -0.05
    metrics_payload["facts"][1]["value"] = 0.0
    metrics_payload["facts"][2]["value"] = 0.0
    _write_json(metrics_path, metrics_payload)

    assert render_metrics_main(argv) == 0
    html = output_path.read_text(encoding="utf-8")
    assert "Annual return, 1 year, net of fees, USD: -5.00% (12 monthly returns)" in html
    assert "Annual volatility, 1 year, net of fees, USD: 0.00% (12 monthly returns)" in html
    assert "Maximum drawdown, 1 year, net of fees, USD: 0.00% (12 monthly returns)" in html
    _probe_metric_unit_validation(metrics_path, returns_path, DOCUMENT_ROOT)


def test_real_document_metrics_link_every_return_page(tmp_path: Path) -> None:
    store = adapt_metric_facts(METRICS_PATH, RETURNS_PATH, DOCUMENT_ROOT)

    assert len(store.records) == 3
    assert all(record.entity_ref == "fund:tsp_c_fund" for record in store.records)
    assert all(record.section == "Return statistics" for record in store.records)
    assert all(record.period == "2025-05-01 to 2026-04-30" for record in store.records)
    assert [record.text for record in store.records] == EXPECTED_TEXTS

    html = render_html(
        store,
        RenderSpec(
            title="Return statistics",
            document_url_template="file://{path}#page={page}",
        ),
    )
    record_ids = {record.record_id for record in store.records}
    _assert_m1r_golden_metrics_and_twelve_links(html, record_ids)
    _probe_metric_unit_validation(
        METRICS_PATH,
        RETURNS_PATH,
        DOCUMENT_ROOT,
        probe_path=tmp_path / "metrics-facts-probe-unit.json",
    )


def _write_json(path: Path, payload: dict[str, Any]) -> bytes:
    raw = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return raw


def _write_resigned_copies(
    work_dir: Path,
    returns_payload: dict[str, Any],
    metrics_payload: dict[str, Any],
) -> tuple[Path, Path]:
    returns_copy = work_dir / "returns-facts.json"
    returns_raw = _write_json(returns_copy, returns_payload)
    returns_sha = hashlib.sha256(returns_raw).hexdigest()
    for fact in metrics_payload["facts"]:
        fact["document_id"] = f"document:{returns_sha}"
        fact["evidence"]["source_id"] = returns_sha
        fact["provenance"]["document"]["source_id"] = returns_sha
    metrics_copy = work_dir / "metrics-facts.json"
    _write_json(metrics_copy, metrics_payload)
    return metrics_copy, returns_copy


@pytest.mark.parametrize(
    "case",
    [
        "metric_wrong_fact_ref",
        "metric_wrong_fact_ref_before_unknown_plural_fact_ref",
        "metric_unknown_plural_fact_ref",
        "metric_zero_source_id",
        "metric_zero_provenance_source_id",
        "returns_september_page_conflict",
        "returns_september_provenance_page_conflict",
        "returns_september_page_anchor_conflict",
        "returns_september_wrong_fact_ref",
        "returns_september_zero_source_id",
        "returns_september_zero_provenance_source_id",
    ],
)
def test_altered_real_document_inputs_exit_2_before_publication(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: str,
) -> None:
    returns_payload = _load(RETURNS_PATH)
    metrics_payload = _load(METRICS_PATH)
    september_fact = next(
        fact for fact in returns_payload["facts"] if fact["period_end"] == "2025-09-30"
    )
    april_fact = next(
        fact for fact in returns_payload["facts"] if fact["period_end"] == "2026-04-30"
    )
    forbidden_substrings: tuple[str, ...] = ()

    if case == "metric_wrong_fact_ref":
        expected_fact = metrics_payload["facts"][0]["variable_id"]
        expected_fields = ("evidence.fact_ref", "variable_id")
        forbidden_substrings = ("locator.fact_refs", "unknown variable_id")
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
        mutated_metrics = _load(metrics_copy)
        mutated_metrics["facts"][0]["evidence"]["fact_ref"] = mutated_metrics["facts"][1][
            "variable_id"
        ]
        _write_json(metrics_copy, mutated_metrics)
    elif case == "metric_wrong_fact_ref_before_unknown_plural_fact_ref":
        expected_fact = metrics_payload["facts"][0]["variable_id"]
        expected_fields = ("evidence.fact_ref", "variable_id")
        forbidden_substrings = ("locator.fact_refs", "unknown variable_id", "var:missing-return")
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
        mutated_metrics = _load(metrics_copy)
        mutated_metrics["facts"][0]["evidence"]["fact_ref"] = mutated_metrics["facts"][1][
            "variable_id"
        ]
        mutated_metrics["facts"][0]["evidence"]["locator"]["fact_refs"][0] = "var:missing-return"
        _write_json(metrics_copy, mutated_metrics)
    elif case == "metric_unknown_plural_fact_ref":
        expected_fact = "var:missing-return"
        expected_fields = ("evidence.locator.fact_refs[0]", "unknown variable_id")
        forbidden_substrings = ("evidence.fact_ref",)
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
        mutated_metrics = _load(metrics_copy)
        mutated_metrics["facts"][0]["evidence"]["locator"]["fact_refs"][0] = expected_fact
        _write_json(metrics_copy, mutated_metrics)
    elif case == "metric_zero_source_id":
        expected_fact = metrics_payload["facts"][0]["variable_id"]
        expected_fields = ("evidence.source_id", "document_id")
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
        mutated_metrics = _load(metrics_copy)
        mutated_metrics["facts"][0]["evidence"]["source_id"] = "0" * 64
        _write_json(metrics_copy, mutated_metrics)
    elif case == "metric_zero_provenance_source_id":
        expected_fact = metrics_payload["facts"][0]["variable_id"]
        expected_fields = ("provenance.document.source_id", "document_id")
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
        mutated_metrics = _load(metrics_copy)
        mutated_metrics["facts"][0]["provenance"]["document"]["source_id"] = "0" * 64
        _write_json(metrics_copy, mutated_metrics)
    elif case == "returns_september_page_conflict":
        expected_fact = september_fact["variable_id"]
        expected_fields = ("evidence.locator.page", "provenance.document.locator.page")
        september_fact["evidence"]["locator"]["page"] = 8
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
    elif case == "returns_september_provenance_page_conflict":
        expected_fact = september_fact["variable_id"]
        expected_fields = ("evidence.locator.page=0", "provenance.document.locator.page=8")
        september_fact["provenance"]["document"]["locator"]["page"] = 8
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
    elif case == "returns_september_page_anchor_conflict":
        expected_fact = september_fact["variable_id"]
        expected_fields = ("evidence.locator.page", "provenance.mirror.page_anchor")
        september_fact["evidence"]["locator"]["page"] = 8
        september_fact["provenance"]["document"]["locator"]["page"] = 8
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
    elif case == "returns_september_wrong_fact_ref":
        expected_fact = september_fact["variable_id"]
        expected_fields = ("evidence.fact_ref", "variable_id")
        september_fact["evidence"]["fact_ref"] = april_fact["variable_id"]
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
    elif case == "returns_september_zero_source_id":
        expected_fact = september_fact["variable_id"]
        expected_fields = ("evidence.source_id", "document_id")
        september_fact["evidence"]["source_id"] = "0" * 64
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )
    else:
        assert case == "returns_september_zero_provenance_source_id"
        expected_fact = september_fact["variable_id"]
        expected_fields = ("provenance.document.source_id", "evidence.source_id")
        september_fact["provenance"]["document"]["source_id"] = "0" * 64
        metrics_copy, returns_copy = _write_resigned_copies(
            tmp_path, returns_payload, metrics_payload
        )

    output_path = tmp_path / "should-not-exist.html"
    exit_code = render_metrics_main(
        [
            "--metrics",
            str(metrics_copy),
            "--returns",
            str(returns_copy),
            "--document-root",
            str(DOCUMENT_ROOT),
            "--out",
            str(output_path),
        ]
    )

    assert exit_code == 2
    assert not output_path.exists()
    stderr = capsys.readouterr().err
    assert "render-metrics:" in stderr
    assert expected_fact in stderr
    for field in expected_fields:
        assert field in stderr
    for forbidden in forbidden_substrings:
        assert forbidden not in stderr


@pytest.mark.parametrize(
    ("fact_index", "mutate", "err_substrings"),
    [
        (
            0,
            lambda fact: fact.update({"unit": "percent_per_year", "value": 31.025}),
            ("metrics.facts[0].unit", "perf.annual_return", "canonical_unit"),
        ),
        (
            0,
            lambda fact: fact.update({"unit": "percent", "value": 31.025}),
            ("metrics.facts[0].unit", "perf.annual_return", "canonical_unit"),
        ),
        (
            0,
            lambda fact: fact.pop("unit"),
            ("metrics.facts[0].unit", "perf.annual_return", "canonical_unit"),
        ),
        (
            0,
            lambda fact: fact.update({"unit": ""}),
            (
                "metrics.facts[0].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_return",
                "ratio_per_year",
            ),
        ),
        (
            0,
            lambda fact: fact.update({"unit": "   "}),
            (
                "metrics.facts[0].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_return",
                "ratio_per_year",
            ),
        ),
        (
            0,
            lambda fact: fact.update({"unit": 123}),
            (
                "metrics.facts[0].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_return",
                "ratio_per_year",
            ),
        ),
        (
            1,
            lambda fact: fact.pop("unit"),
            ("metrics.facts[1].unit", "perf.annual_volatility", "canonical_unit"),
        ),
        (
            1,
            lambda fact: fact.update({"unit": ""}),
            (
                "metrics.facts[1].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_volatility",
                "ratio_per_year",
            ),
        ),
        (
            1,
            lambda fact: fact.update({"unit": "   "}),
            (
                "metrics.facts[1].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_volatility",
                "ratio_per_year",
            ),
        ),
        (
            1,
            lambda fact: fact.update({"unit": 123}),
            (
                "metrics.facts[1].unit",
                *_NONEMPTY_UNIT_DIAGNOSTICS,
                "perf.annual_volatility",
                "ratio_per_year",
            ),
        ),
        (
            1,
            lambda fact: fact.update({"unit": "ratio"}),
            ("metrics.facts[1].unit", "perf.annual_volatility", "canonical_unit"),
        ),
        (
            1,
            lambda fact: fact.update({"unit": "percent_per_year", "value": 13.4142}),
            ("metrics.facts[1].unit", "perf.annual_volatility", "canonical_unit"),
        ),
        (
            1,
            lambda fact: fact.update({"value": -0.13414272927811563}),
            ("metrics.facts[1].value", "perf.annual_volatility", "non_negative"),
        ),
        (
            2,
            lambda fact: fact.update({"value": -0.05702152000000005}),
            ("metrics.facts[2].value", "perf.max_drawdown", "non_negative"),
        ),
        (
            2,
            lambda fact: fact.update({"value": -0.1}),
            ("metrics.facts[2].value", "perf.max_drawdown", "non_negative"),
        ),
        (
            2,
            lambda fact: fact.update({"unit": "percent"}),
            ("metrics.facts[2].unit", "perf.max_drawdown", "canonical_unit"),
        ),
        (
            2,
            lambda fact: fact.update({"unit": "ratio_per_year"}),
            ("metrics.facts[2].unit", "perf.max_drawdown", "canonical_unit"),
        ),
    ],
)
def test_real_document_metrics_cli_refuses_invalid_unit_or_sign(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fact_index: int,
    mutate: Callable[[dict[str, Any]], None],
    err_substrings: tuple[str, ...],
) -> None:
    work = tmp_path / "work"
    shutil.copytree(FIXTURE_DIR, work)
    metrics_path = work / "metrics-facts.json"
    returns_path = work / "returns-facts.json"
    output_path = tmp_path / "return-statistics.html"
    argv = [
        "--metrics",
        str(metrics_path),
        "--returns",
        str(returns_path),
        "--document-root",
        str(DOCUMENT_ROOT),
        "--out",
        str(output_path),
        "--title",
        "Return statistics",
    ]

    assert render_metrics_main(argv) == 0
    golden_html = output_path.read_bytes()

    metrics_payload = _load(metrics_path)
    mutate(metrics_payload["facts"][fact_index])
    _write_json(metrics_path, metrics_payload)

    assert render_metrics_main(argv) == 2
    err = capsys.readouterr().err
    assert "render-metrics:" in err
    for part in err_substrings:
        assert part in err
    assert output_path.read_bytes() == golden_html

    assert render_metrics_main([*argv, "--force"]) == 2
    assert output_path.read_bytes() == golden_html


def test_committed_upstream_files_match_pins(tmp_path: Path) -> None:
    pins = _load(PINS_PATH)
    assert set(pins) == {"inv-man-intake-real-documents-returns", "trend-metrics-real-documents"}

    returns_pin = pins["inv-man-intake-real-documents-returns"]
    metrics_pin = pins["trend-metrics-real-documents"]
    assert returns_pin["repo"] == "stranske/Inv-Man-Intake"
    assert returns_pin["commit"] == "ec9b4399149f994c24f34e41b12689ba3e53bbf0"
    assert metrics_pin["repo"] == "stranske/Trend_Model_Project"
    for pin in (returns_pin, metrics_pin):
        assert len(pin["commit"]) == 40
        assert pin["command"]

    returns_sha = _sha256(RETURNS_PATH)
    assert returns_sha == returns_pin["sha256"]
    assert returns_sha == "daa0d4dbcb69da3dfc8147d16a65c15cb93841b9a71b0ea041b6c871c78e32fe"
    assert _sha256(METRICS_PATH) == metrics_pin["sha256"]

    metric_facts = _load(METRICS_PATH)["facts"]
    assert len(metric_facts) == 3
    for fact in metric_facts:
        assert fact["document_id"] == f"document:{returns_sha}"

    pinned_metric_fields = [
        {
            "ontology_key": "perf.annual_return",
            "value": 0.3102503393651732,
            "unit": "ratio_per_year",
            "return_basis": "net",
            "currency": "USD",
            "window_start": "2025-05-01",
            "window_end": "2026-04-30",
        },
        {
            "ontology_key": "perf.annual_volatility",
            "value": 0.13414272927811563,
            "unit": "ratio_per_year",
            "return_basis": "net",
            "currency": "USD",
            "window_start": "2025-05-01",
            "window_end": "2026-04-30",
        },
        {
            "ontology_key": "perf.max_drawdown",
            "value": 0.05702152000000005,
            "unit": "ratio",
            "return_basis": "net",
            "currency": "USD",
            "window_start": "2025-05-01",
            "window_end": "2026-04-30",
        },
    ]
    for fact, expected in zip(metric_facts, pinned_metric_fields, strict=True):
        assert fact["ontology_key"] == expected["ontology_key"]
        assert fact["value"] == expected["value"]
        assert fact["unit"] == expected["unit"]
        assert fact["return_basis"] == expected["return_basis"]
        assert fact["currency"] == expected["currency"]
        assert fact["window_start"] == expected["window_start"]
        assert fact["window_end"] == expected["window_end"]
        if expected["ontology_key"] != "perf.annual_return":
            assert fact["value"] >= 0

    adapt_metric_facts(METRICS_PATH, RETURNS_PATH, DOCUMENT_ROOT)
    _probe_metric_unit_validation(
        METRICS_PATH,
        RETURNS_PATH,
        DOCUMENT_ROOT,
        probe_path=tmp_path / "metrics-facts-probe-unit.json",
    )


def test_joins_file_declares_m1r() -> None:
    joins = _load(JOINS_PATH)["joins"]
    assert [join["id"] for join in joins[:3]] == ["J3", "J3R", "M1R"]
    m1r = joins[2]
    assert m1r == {
        "id": "M1R",
        "stage": "real_documents",
        "upstream": "stranske/Trend_Model_Project",
        "test": (
            "tests/store/test_join_trend_metrics_real_documents.py::"
            "test_real_document_metrics_link_every_return_page"
        ),
    }
