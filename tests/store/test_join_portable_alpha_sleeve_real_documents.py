"""Join test: render Portable-Alpha's simulated sleeve metrics on real FRTIB returns.

The committed folder holds Portable-Alpha-Extension-Model's sleeve-study facts, pinned in
its ``PINS.json`` and calibrated against the twelve Inv-Man-Intake FRTIB C Fund monthly
returns already committed for join ``M1R``. No PDFs and no network are needed: links are
built from the returns file's mirror paths under a fixed document root.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store import StoreValidationError
from deliverable_render.store.metric_facts import adapt_metric_facts

UPSTREAM_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "upstream"
FIXTURE_DIR = UPSTREAM_DIR / "portable-alpha-sleeve-real-documents"
SLEEVE_FACTS_PATH = FIXTURE_DIR / "sleeve-facts.json"
PINS_PATH = FIXTURE_DIR / "PINS.json"
RETURNS_PATH = UPSTREAM_DIR / "trend-metrics-real-documents" / "returns-facts.json"
JOINS_PATH = Path(__file__).resolve().parents[2] / "interop" / "joins.json"
DOCUMENT_ROOT = Path("/frtib")

EXPECTED_LABELS_BY_KEY: dict[str, str] = {
    "sim.annual_return": "Simulated annual return",
    "sim.annual_volatility": "Simulated annual volatility",
    "sim.max_drawdown": "Simulated maximum drawdown (worst path)",
}
APRIL_LINK_SUFFIX = "/source/frtib-ipr-2026-04.pdf#page=6"
EXPECTED_OTHER_MONTHS = {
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


class _RecordRowLinks(HTMLParser):
    """Collect rendered record-row cells and hrefs grouped by record ID."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links_by_record: dict[str, list[str]] = {}
        self.cells_by_record: dict[str, list[str]] = {}
        self._in_record_row = False
        self._in_row_header = False
        self._current_record_id: str | None = None
        self._header_parts: list[str] = []
        self._cell_parts: list[str] | None = None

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
        elif tag == "td" and self._current_record_id is not None:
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
            self.cells_by_record.setdefault(record_id, [])
            self._in_row_header = False
        elif tag == "td" and self._cell_parts is not None and self._current_record_id is not None:
            self.cells_by_record[self._current_record_id].append("".join(self._cell_parts).strip())
            self._cell_parts = None
        elif tag == "tr" and self._in_record_row:
            self._in_record_row = False
            self._current_record_id = None


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _render_and_verify_sleeve_study(sleeve_facts_path: Path) -> None:
    raw_facts = _load(sleeve_facts_path)["facts"]
    label_by_record_id = {
        fact["variable_id"]: EXPECTED_LABELS_BY_KEY[fact["ontology_key"]] for fact in raw_facts
    }

    store = adapt_metric_facts(sleeve_facts_path, RETURNS_PATH, DOCUMENT_ROOT)
    assert len(store.records) == len(raw_facts)
    assert len(store.records) > 0

    records_by_agent: dict[str, list[str]] = defaultdict(list)
    labels_by_agent: dict[str, set[str]] = defaultdict(set)
    for record in store.records:
        records_by_agent[record.entity_ref].append(record.record_id)
        assert record.section == "Sleeve study"
        assert record.period == "simulated: 500 paths x 12 months, seed 42"
        assert record.period.endswith("seed 42")
        expected_label = label_by_record_id[record.record_id]
        labels_by_agent[record.entity_ref].add(expected_label)
        assert record.text.startswith(f"{expected_label}: ")
        assert record.text.endswith("(calibrated on 12 monthly returns)")

    assert len(records_by_agent) >= 1
    expected_label_set = set(EXPECTED_LABELS_BY_KEY.values())
    for agent, agent_records in records_by_agent.items():
        assert len(agent_records) == 3
        assert labels_by_agent[agent] == expected_label_set

    html = render_html(
        store,
        RenderSpec(
            title="Sleeve study",
            document_url_template="file://{path}#page={page}",
        ),
    )
    for record in store.records:
        assert record.text in html

    parser = _RecordRowLinks()
    parser.feed(html)
    record_ids = {record.record_id for record in store.records}
    assert set(parser.links_by_record) == record_ids
    assert set(parser.cells_by_record) == record_ids

    for record in store.records:
        cells = parser.cells_by_record[record.record_id]
        assert cells[:4] == [
            record.entity_ref,
            "simulated: 500 paths x 12 months, seed 42",
            "Sleeve study",
            record.text,
        ]
        hrefs = parser.links_by_record[record.record_id]
        assert len(hrefs) == 12
        april = [href for href in hrefs if href.endswith(APRIL_LINK_SUFFIX)]
        assert len(april) == 1
        others = [href for href in hrefs if not href.endswith(APRIL_LINK_SUFFIX)]
        assert len(others) == 11
        other_files: set[str] = set()
        for href in others:
            assert "/source/frtib-ipr-" in href
            assert href.endswith(".pdf#page=1")
            other_files.add(href.rsplit("/", 1)[1].removesuffix("#page=1"))
        assert other_files == EXPECTED_OTHER_MONTHS


def test_real_document_sleeve_study_links_every_index_return_page() -> None:
    _render_and_verify_sleeve_study(SLEEVE_FACTS_PATH)


def test_committed_sleeve_facts_match_pins() -> None:
    pins = _load(PINS_PATH)
    assert set(pins) == {"portable-alpha-sleeve-real-documents"}

    sleeve_pin = pins["portable-alpha-sleeve-real-documents"]
    assert sleeve_pin["repo"] == "stranske/Portable-Alpha-Extension-Model"
    assert len(sleeve_pin["commit"]) == 40
    assert sleeve_pin["command"]
    assert _sha256(SLEEVE_FACTS_PATH) == sleeve_pin["sha256"]

    returns_sha = _sha256(RETURNS_PATH)
    expected_doc_id = f"document:{returns_sha}"
    sleeve_facts = _load(SLEEVE_FACTS_PATH)["facts"]
    assert len(sleeve_facts) > 0
    for fact in sleeve_facts:
        assert fact["document_id"] == expected_doc_id


def test_joins_file_declares_p1r() -> None:
    joins = _load(JOINS_PATH)["joins"]
    assert [join["id"] for join in joins][-2:] == ["M1R", "P1R"]
    assert joins[-1] == {
        "id": "P1R",
        "stage": "real_documents",
        "upstream": "stranske/Portable-Alpha-Extension-Model",
        "test": (
            "tests/store/test_join_portable_alpha_sleeve_real_documents.py::"
            "test_real_document_sleeve_study_links_every_index_return_page"
        ),
    }


def test_unknown_fact_ref_in_sleeve_facts_is_refused(tmp_path: Path) -> None:
    payload = _load(SLEEVE_FACTS_PATH)
    payload["facts"][0]["evidence"]["locator"]["fact_refs"][0] = "var:unknown-index-return"
    broken_path = tmp_path / "sleeve-facts-broken.json"
    _write_json(broken_path, payload)

    with pytest.raises(StoreValidationError, match="unknown variable_id"):
        adapt_metric_facts(broken_path, RETURNS_PATH, DOCUMENT_ROOT)

    with pytest.raises(StoreValidationError, match="unknown variable_id"):
        _render_and_verify_sleeve_study(broken_path)


@pytest.mark.parametrize(
    ("fact_index", "mutate", "match"),
    [
        (
            0,
            lambda fact: fact.pop("simulation"),
            r"metrics\.facts\[0\]\.simulation must be a JSON object",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"n_simulations": 0}),
            r"metrics\.facts\[0\]\.simulation\.n_simulations must be a positive integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"n_simulations": True}),
            r"metrics\.facts\[0\]\.simulation\.n_simulations must be a positive integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"n_months": 0}),
            r"metrics\.facts\[0\]\.simulation\.n_months must be a positive integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"n_months": -12}),
            r"metrics\.facts\[0\]\.simulation\.n_months must be a positive integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"n_months": True}),
            r"metrics\.facts\[0\]\.simulation\.n_months must be a positive integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"seed": -1}),
            r"metrics\.facts\[0\]\.simulation\.seed must be a nonnegative integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].update({"seed": False}),
            r"metrics\.facts\[0\]\.simulation\.seed must be a nonnegative integer",
        ),
        (
            0,
            lambda fact: fact["simulation"].pop("seed"),
            r"metrics\.facts\[0\]\.simulation\.seed must be a nonnegative integer",
        ),
        (
            0,
            lambda fact: fact.update({"unit": "percent_per_year"}),
            r"metrics\.facts\[0\]\.unit.*sim\.annual_return.*canonical_unit",
        ),
        (
            1,
            lambda fact: fact.update({"value": -0.05}),
            r"metrics\.facts\[1\]\.value must be non-negative.*sim\.annual_volatility",
        ),
        (
            2,
            lambda fact: fact.update({"unit": "ratio_per_year"}),
            r"metrics\.facts\[2\]\.unit.*sim\.max_drawdown.*canonical_unit",
        ),
        (
            2,
            lambda fact: fact.update({"value": -0.01}),
            r"metrics\.facts\[2\]\.value must be non-negative.*sim\.max_drawdown",
        ),
    ],
)
def test_invalid_simulation_metadata_or_unit_is_refused(
    tmp_path: Path,
    fact_index: int,
    mutate: Any,
    match: str,
) -> None:
    payload = _load(SLEEVE_FACTS_PATH)
    mutate(payload["facts"][fact_index])
    broken_path = tmp_path / "sleeve-facts-invalid.json"
    _write_json(broken_path, payload)

    with pytest.raises(StoreValidationError, match=match):
        adapt_metric_facts(broken_path, RETURNS_PATH, DOCUMENT_ROOT)


def test_zero_seed_and_negative_annual_return_are_accepted(tmp_path: Path) -> None:
    payload = _load(SLEEVE_FACTS_PATH)
    payload["facts"][0]["value"] = -0.0425
    for fact in payload["facts"]:
        fact["simulation"]["seed"] = 0
    zero_seed_path = tmp_path / "sleeve-facts-seed-0.json"
    _write_json(zero_seed_path, payload)

    store = adapt_metric_facts(zero_seed_path, RETURNS_PATH, DOCUMENT_ROOT)
    assert all(
        record.period == "simulated: 500 paths x 12 months, seed 0" for record in store.records
    )
    assert store.records[0].text == (
        "Simulated annual return: -4.25% (calibrated on 12 monthly returns)"
    )
