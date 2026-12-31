"""Adapt computed return-statistic fact sets into a Deliverable-Render Store."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, timedelta
from pathlib import Path, PureWindowsPath
from typing import Any

from deliverable_render.store import Document, EvidencePointer, Record, Store, StoreValidationError

FACT_SET_SCHEMA_VERSION = "fact-set/v1"
TRACKED_VARIABLE_SCHEMA_VERSION = "tracked-variable/v1"
SECTION_NAME = "Return statistics"
SLEEVE_SECTION_NAME = "Sleeve study"
METRIC_LABELS: dict[str, str] = {
    "perf.annual_return": "Annual return",
    "perf.annual_volatility": "Annual volatility",
    "perf.max_drawdown": "Maximum drawdown",
    "sim.annual_return": "Simulated annual return",
    "sim.annual_volatility": "Simulated annual volatility",
    "sim.max_drawdown": "Simulated maximum drawdown (worst path)",
}
METRIC_CANONICAL_UNITS: dict[str, str] = {
    "perf.annual_return": "ratio_per_year",
    "perf.annual_volatility": "ratio_per_year",
    "perf.max_drawdown": "ratio",
    "sim.annual_return": "ratio_per_year",
    "sim.annual_volatility": "ratio_per_year",
    "sim.max_drawdown": "ratio",
}
_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")

METRIC_SIGN_RULES: dict[str, str] = {
    "perf.annual_return": "any",
    "perf.annual_volatility": "non_negative",
    "perf.max_drawdown": "non_negative",
    "sim.annual_return": "any",
    "sim.annual_volatility": "non_negative",
    "sim.max_drawdown": "non_negative",
}


def _validate_metric_unit_and_sign(
    ontology_key: str,
    unit: Any,
    value: float,
    prefix: str,
) -> None:
    expected_unit = METRIC_CANONICAL_UNITS[ontology_key]
    unit_field = f"{prefix}.unit"
    if unit is None:
        raise StoreValidationError(
            f"{unit_field} is required for ontology_key {ontology_key!r} "
            f"(canonical_unit rule: {expected_unit!r})"
        )
    if not isinstance(unit, str) or not unit.strip():
        raise StoreValidationError(
            f"{unit_field} must be a nonempty string for ontology_key {ontology_key!r} "
            f"(canonical_unit rule: {expected_unit!r})"
        )
    if unit != expected_unit:
        raise StoreValidationError(
            f"{unit_field} {unit!r} must be {expected_unit!r} for ontology_key "
            f"{ontology_key!r} (canonical_unit rule)"
        )
    sign_rule = METRIC_SIGN_RULES[ontology_key]
    if sign_rule == "non_negative" and value < 0:
        raise StoreValidationError(
            f"{prefix}.value must be non-negative for ontology_key {ontology_key!r} "
            f"({sign_rule} sign rule)"
        )


def _reject_nonfinite(value: str) -> None:
    raise StoreValidationError(f"invalid JSON numeric constant: {value}")


def _mapping(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise StoreValidationError(f"{field} must be a JSON object")
    return value


def _nonempty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StoreValidationError(f"{field} must be a nonempty string")
    return value


def _validate_optional_evidence_identity(
    evidence: dict[str, Any],
    *,
    fact_entity_ref: str,
    source_id: str,
    variable_id: str,
    prefix: str,
) -> None:
    if "entity_ref" in evidence:
        evidence_entity = _nonempty_str(evidence.get("entity_ref"), f"{prefix}.evidence.entity_ref")
        if evidence_entity != fact_entity_ref:
            raise StoreValidationError(
                f"{prefix} ({variable_id}): evidence.entity_ref {evidence_entity!r} "
                f"does not match entity_ref {fact_entity_ref!r}"
            )
    document_ref = evidence.get("document_ref")
    if isinstance(document_ref, dict) and "sha256" in document_ref:
        document_sha = document_ref.get("sha256")
        if (
            isinstance(document_sha, str)
            and _SHA256_HEX.fullmatch(document_sha)
            and document_sha.lower() != source_id.lower()
        ):
            raise StoreValidationError(
                f"{prefix} ({variable_id}): evidence.document_ref.sha256 "
                f"{document_sha!r} does not match evidence.source_id {source_id!r}"
            )


def _positive_int(value: Any, field: str) -> int:
    if type(value) is not int or value <= 0:
        raise StoreValidationError(f"{field} must be a positive integer")
    return value


def _nonnegative_int(value: Any, field: str) -> int:
    if type(value) is not int or value < 0:
        raise StoreValidationError(f"{field} must be a nonnegative integer")
    return value


def _iso_date(value: Any, field: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise StoreValidationError(f"{field} must be a nonempty ISO-8601 date string")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise StoreValidationError(f"{field} must be a valid ISO-8601 date string") from exc


def _add_years(start: date, years: int) -> date | None:
    """Return the anniversary of ``start``, or None when it is past ``date.max``."""
    if start.year + years > date.max.year:
        return None
    try:
        return start.replace(year=start.year + years)
    except ValueError:
        # Feb 29 → last day of February in the target year.
        return start.replace(year=start.year + years, day=28)


def _spans_more_than_one_year(window_start: str, window_end: str) -> bool:
    first_anniversary = _add_years(_iso_date(window_start, "window_start"), 1)
    return (
        first_anniversary is not None and _iso_date(window_end, "window_end") >= first_anniversary
    )


def _window_label(window_start: str, window_end: str) -> tuple[str, int | None]:
    """Return a human window label and whole-year count when the span is exact."""
    start = _iso_date(window_start, "window_start")
    end = _iso_date(window_end, "window_end")
    if end < start:
        raise StoreValidationError("window_end must be on or after window_start")
    for years in range(1, 501):
        anniversary = _add_years(start, years)
        if anniversary is None or anniversary - timedelta(days=1) > end:
            break
        if anniversary - timedelta(days=1) == end:
            if years == 1:
                return "1 year", 1
            return f"{years} years", years
    return f"{window_start} to {window_end}", None


def _return_basis(value: Any, field: str) -> str:
    basis = _nonempty_str(value, field)
    if basis not in ("net", "gross"):
        raise StoreValidationError(f"{field} must be 'net' or 'gross'")
    return basis


def _currency_code(value: Any, field: str) -> str:
    currency = _nonempty_str(value, field)
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise StoreValidationError(f"{field} must be a three-letter ISO 4217 currency code")
    return currency


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise StoreValidationError(f"{field} must be a finite number")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise StoreValidationError(f"{field} must be a finite number") from exc
    if not math.isfinite(numeric):
        raise StoreValidationError(f"{field} must be a finite number")
    return numeric


def _load_fact_set(raw_bytes: bytes, label: str) -> list[dict[str, Any]]:
    try:
        decoded = json.loads(raw_bytes.decode("utf-8"), parse_constant=_reject_nonfinite)
    except (UnicodeDecodeError, ValueError) as exc:
        raise StoreValidationError(f"{label}: invalid JSON ({exc})") from exc
    data = _mapping(decoded, label)
    schema_version = data.get("schema_version")
    if schema_version != FACT_SET_SCHEMA_VERSION:
        raise StoreValidationError(
            f"{label}: unsupported schema_version {schema_version!r}; "
            f"expected {FACT_SET_SCHEMA_VERSION!r}"
        )
    raw_facts = data.get("facts")
    if not isinstance(raw_facts, list):
        raise StoreValidationError(f"{label}.facts must be an array")
    facts: list[dict[str, Any]] = []
    for index, item in enumerate(raw_facts):
        fact = _mapping(item, f"{label}.facts[{index}]")
        if "schema_version" in fact and fact["schema_version"] != TRACKED_VARIABLE_SCHEMA_VERSION:
            raise StoreValidationError(
                f"{label}.facts[{index}].schema_version must be {TRACKED_VARIABLE_SCHEMA_VERSION!r}"
            )
        facts.append(fact)
    return facts


def _sha256_hex_for_path(path: str, cache: dict[str, str]) -> str:
    cached = cache.get(path)
    if cached is not None:
        return cached
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    cache[path] = digest
    return digest


def _resolve_blob_path(blob_path: str, document_root: Path, field: str) -> str:
    if (
        Path(blob_path).is_absolute()
        or PureWindowsPath(blob_path).is_absolute()
        or PureWindowsPath(blob_path).drive
        or PureWindowsPath(blob_path).root
        or "\\" in blob_path
    ):
        raise StoreValidationError(f"{field} must be a relative POSIX path inside document_root")
    resolved = (document_root / blob_path).resolve()
    if resolved == document_root or not resolved.is_relative_to(document_root):
        raise StoreValidationError(f"{field} resolves outside document_root")
    return str(resolved)


def adapt_metric_facts(
    metrics_path: str | Path,
    returns_path: str | Path,
    document_root: str | Path,
) -> Store:
    """Adapt computed metric facts and their source return facts into a render Store."""
    metrics_file = Path(metrics_path)
    returns_file = Path(returns_path)
    root = Path(document_root).resolve()

    returns_bytes = returns_file.read_bytes()
    expected_source_id = hashlib.sha256(returns_bytes).hexdigest()
    expected_document_id = f"document:{expected_source_id}"
    returns_facts = _load_fact_set(returns_bytes, "returns file")

    returns_by_id: dict[str, dict[str, Any]] = {}
    for index, fact in enumerate(returns_facts):
        variable_id = _nonempty_str(fact.get("variable_id"), f"returns.facts[{index}].variable_id")
        if variable_id in returns_by_id:
            raise StoreValidationError(f"Duplicate variable_id in returns file: {variable_id!r}")
        returns_by_id[variable_id] = fact

    metrics_facts = _load_fact_set(metrics_file.read_bytes(), "metrics file")
    if not metrics_facts:
        raise StoreValidationError("metrics file contains no facts")

    records: list[Record] = []
    documents_by_id: dict[str, str] = {}
    file_hash_cache: dict[str, str] = {}

    for index, fact in enumerate(metrics_facts):
        prefix = f"metrics.facts[{index}]"
        ontology_key = _nonempty_str(fact.get("ontology_key"), f"{prefix}.ontology_key")
        label = METRIC_LABELS.get(ontology_key)
        if label is None:
            allowed = ", ".join(sorted(METRIC_LABELS))
            raise StoreValidationError(
                f"{prefix}.ontology_key {ontology_key!r} is not supported; expected one of {allowed}"
            )

        document_id = _nonempty_str(fact.get("document_id"), f"{prefix}.document_id")
        if document_id != expected_document_id:
            raise StoreValidationError(
                f"{prefix}.document_id {document_id!r} does not match returns file "
                f"digest {expected_document_id!r}"
            )

        variable_id = _nonempty_str(fact.get("variable_id"), f"{prefix}.variable_id")
        entity_ref = _nonempty_str(fact.get("entity_ref"), f"{prefix}.entity_ref")
        is_simulated = ontology_key.startswith("sim.")
        simulation_spec: tuple[int, int, int] | None = None
        window_start = ""
        window_end = ""
        return_basis = ""
        currency = ""
        if is_simulated:
            simulation = _mapping(fact.get("simulation"), f"{prefix}.simulation")
            simulation_spec = (
                _positive_int(
                    simulation.get("n_simulations"), f"{prefix}.simulation.n_simulations"
                ),
                _positive_int(simulation.get("n_months"), f"{prefix}.simulation.n_months"),
                _nonnegative_int(simulation.get("seed"), f"{prefix}.simulation.seed"),
            )
        else:
            window_start = _nonempty_str(fact.get("window_start"), f"{prefix}.window_start")
            window_end = _nonempty_str(fact.get("window_end"), f"{prefix}.window_end")
            return_basis = _return_basis(fact.get("return_basis"), f"{prefix}.return_basis")
            currency = _currency_code(fact.get("currency"), f"{prefix}.currency")
        value = _finite_number(fact.get("value"), f"{prefix}.value")
        _validate_metric_unit_and_sign(ontology_key, fact.get("unit"), value, prefix)

        evidence = _mapping(fact.get("evidence"), f"{prefix}.evidence")
        if evidence.get("method") != "computed":
            raise StoreValidationError(f"{prefix}.evidence.method must be 'computed'")
        fact_ref = _nonempty_str(evidence.get("fact_ref"), f"{prefix}.evidence.fact_ref")
        if fact_ref != variable_id:
            raise StoreValidationError(
                f"{prefix} ({variable_id}): evidence.fact_ref {fact_ref!r} does not match "
                f"variable_id {variable_id!r}"
            )
        metric_source_id = _nonempty_str(evidence.get("source_id"), f"{prefix}.evidence.source_id")
        if metric_source_id != expected_source_id:
            raise StoreValidationError(
                f"{prefix} ({variable_id}): evidence.source_id {metric_source_id!r} does not "
                f"match document_id {document_id!r} (returns file digest {expected_source_id!r})"
            )
        _validate_optional_evidence_identity(
            evidence,
            fact_entity_ref=entity_ref,
            source_id=metric_source_id,
            variable_id=variable_id,
            prefix=prefix,
        )
        if "provenance" in fact:
            metric_prov_map = _mapping(fact.get("provenance"), f"{prefix}.provenance")
            if "document" in metric_prov_map:
                metric_prov_doc_map = _mapping(
                    metric_prov_map.get("document"), f"{prefix}.provenance.document"
                )
                if "source_id" in metric_prov_doc_map:
                    prov_source_id = _nonempty_str(
                        metric_prov_doc_map.get("source_id"),
                        f"{prefix}.provenance.document.source_id",
                    )
                    if prov_source_id != expected_source_id:
                        raise StoreValidationError(
                            f"{prefix} ({variable_id}): provenance.document.source_id "
                            f"{prov_source_id!r} does not match document_id {document_id!r} "
                            f"(returns file digest {expected_source_id!r})"
                        )
        locator = _mapping(evidence.get("locator"), f"{prefix}.evidence.locator")
        raw_refs = locator.get("fact_refs")
        if not isinstance(raw_refs, list) or not raw_refs:
            raise StoreValidationError(
                f"{prefix}.evidence.locator.fact_refs must be a nonempty array"
            )

        pointers: list[EvidencePointer] = []
        seen_refs: set[str] = set()
        input_frequencies: set[Any] = set()
        for ref_index, raw_ref in enumerate(raw_refs):
            ref_field = f"{prefix}.evidence.locator.fact_refs[{ref_index}]"
            ref_id = _nonempty_str(raw_ref, ref_field)
            if ref_id in seen_refs:
                raise StoreValidationError(f"{ref_field} duplicates variable_id {ref_id!r}")
            seen_refs.add(ref_id)

            input_fact = returns_by_id.get(ref_id)
            if input_fact is None:
                raise StoreValidationError(f"{ref_field} references unknown variable_id {ref_id!r}")
            if input_fact.get("ontology_key") != "perf.period_return":
                raise StoreValidationError(
                    f"returns[{ref_id}].ontology_key must be 'perf.period_return'"
                )
            input_frequencies.add(input_fact.get("frequency"))

            input_evidence = _mapping(input_fact.get("evidence"), f"returns[{ref_id}].evidence")
            input_fact_ref = _nonempty_str(
                input_evidence.get("fact_ref"), f"returns[{ref_id}].evidence.fact_ref"
            )
            if input_fact_ref != ref_id:
                raise StoreValidationError(
                    f"returns[{ref_id}]: evidence.fact_ref {input_fact_ref!r} does not match "
                    f"variable_id {ref_id!r}"
                )
            source_id = _nonempty_str(
                input_evidence.get("source_id"), f"returns[{ref_id}].evidence.source_id"
            )
            input_entity_ref = _nonempty_str(
                input_fact.get("entity_ref"), f"returns[{ref_id}].entity_ref"
            )
            _validate_optional_evidence_identity(
                input_evidence,
                fact_entity_ref=input_entity_ref,
                source_id=source_id,
                variable_id=ref_id,
                prefix=f"returns[{ref_id}]",
            )
            input_document_id = _nonempty_str(
                input_fact.get("document_id"), f"returns[{ref_id}].document_id"
            )
            if input_document_id != f"document:{source_id}":
                raise StoreValidationError(
                    f"returns[{ref_id}]: evidence.source_id {source_id!r} does not match "
                    f"document_id {input_document_id!r}"
                )
            input_locator = _mapping(
                input_evidence.get("locator"), f"returns[{ref_id}].evidence.locator"
            )
            page = input_locator.get("page")
            if type(page) is not int or page < 0:
                raise StoreValidationError(
                    f"returns[{ref_id}].evidence.locator.page must be a nonnegative integer"
                )
            document_ref = input_evidence.get("document_ref")
            if isinstance(document_ref, dict) and "page" in document_ref:
                document_page_field = f"returns[{ref_id}].evidence.document_ref.page"
                document_page = document_ref.get("page")
                if type(document_page) is bool or isinstance(document_page, str):
                    raise StoreValidationError(
                        f"{document_page_field} must be a nonnegative integer"
                    )
                if type(document_page) is int:
                    document_page_int = document_page
                elif type(document_page) is float and document_page.is_integer():
                    document_page_int = int(document_page)
                else:
                    raise StoreValidationError(
                        f"{document_page_field} must be a nonnegative integer"
                    )
                if document_page_int < 0:
                    raise StoreValidationError(
                        f"{document_page_field} must be a nonnegative integer"
                    )
                if document_page_int != page:
                    raise StoreValidationError(
                        f"returns[{ref_id}]: locator.page={page} conflicts with "
                        f"document_ref.page={document_page}"
                    )

            provenance = _mapping(input_fact.get("provenance"), f"returns[{ref_id}].provenance")
            prov_doc = _mapping(
                provenance.get("document"), f"returns[{ref_id}].provenance.document"
            )
            if "source_id" in prov_doc:
                prov_source_id = _nonempty_str(
                    prov_doc.get("source_id"),
                    f"returns[{ref_id}].provenance.document.source_id",
                )
                if prov_source_id != source_id:
                    raise StoreValidationError(
                        f"returns[{ref_id}]: provenance.document.source_id {prov_source_id!r} "
                        f"conflicts with evidence.source_id {source_id!r}"
                    )
            if "locator" in prov_doc:
                prov_locator_map = _mapping(
                    prov_doc.get("locator"), f"returns[{ref_id}].provenance.document.locator"
                )
                if "page" in prov_locator_map:
                    prov_page = prov_locator_map.get("page")
                    if type(prov_page) is not int or prov_page < 0:
                        raise StoreValidationError(
                            f"returns[{ref_id}].provenance.document.locator.page must be a "
                            "nonnegative integer"
                        )
                    if prov_page != page:
                        raise StoreValidationError(
                            f"returns[{ref_id}]: evidence.locator.page={page} conflicts with "
                            f"provenance.document.locator.page={prov_page}"
                        )

            excerpt = input_evidence.get("excerpt")
            if excerpt is not None and not isinstance(excerpt, str):
                raise StoreValidationError(
                    f"returns[{ref_id}].evidence.excerpt must be a string or null"
                )

            mirror = _mapping(provenance.get("mirror"), f"returns[{ref_id}].provenance.mirror")
            if "page_anchor" in mirror:
                page_anchor = _nonempty_str(
                    mirror.get("page_anchor"),
                    f"returns[{ref_id}].provenance.mirror.page_anchor",
                )
                expected_page_anchor = f"#page={page + 1}"
                if page_anchor != expected_page_anchor:
                    raise StoreValidationError(
                        f"returns[{ref_id}]: evidence.locator.page={page} conflicts with "
                        f"provenance.mirror.page_anchor={page_anchor!r} "
                        f"(expected {expected_page_anchor!r})"
                    )
            blob_path = _nonempty_str(
                mirror.get("blob_path"), f"returns[{ref_id}].provenance.mirror.blob_path"
            )
            resolved_path = _resolve_blob_path(
                blob_path, root, f"returns[{ref_id}].provenance.mirror.blob_path"
            )
            existing_path = documents_by_id.get(source_id)
            if existing_path is not None and existing_path != resolved_path:
                raise StoreValidationError(
                    f"conflicting blob_path for source {source_id!r}: "
                    f"{existing_path!r} vs {resolved_path!r}"
                )
            if source_id not in documents_by_id:
                resolved_file = Path(resolved_path)
                if resolved_file.is_file():
                    try:
                        file_digest = _sha256_hex_for_path(resolved_path, file_hash_cache)
                    except FileNotFoundError:
                        file_digest = None
                    if file_digest is not None and file_digest != source_id:
                        raise StoreValidationError(
                            f"returns[{ref_id}]: mirror file at {resolved_path!r} has digest "
                            f"{file_digest!r}, expected evidence.source_id {source_id!r}"
                        )
            documents_by_id[source_id] = resolved_path

            pointers.append(
                EvidencePointer(
                    stable_id=source_id,
                    page=page + 1,
                    quote=excerpt or "",
                )
            )

        metric_frequency = fact.get("frequency")
        returns_label = (
            "monthly returns"
            if input_frequencies == {"M"} and metric_frequency in (None, "M")
            else "returns"
        )
        if simulation_spec is not None:
            n_simulations, n_months, seed = simulation_spec
            period = f"simulated: {n_simulations} paths x {n_months} months, seed {seed}"
            section = SLEEVE_SECTION_NAME
            metric_text = f"{label}: {value:.2%} (calibrated on {len(pointers)} {returns_label})"
        else:
            window_label, whole_years = _window_label(window_start, window_end)
            annualised = (
                ", annualised"
                if METRIC_CANONICAL_UNITS[ontology_key] == "ratio_per_year"
                and _spans_more_than_one_year(window_start, window_end)
                else ""
            )
            basis_phrase = "net" if return_basis == "net" else "gross"
            period = f"{window_start} to {window_end}"
            section = SECTION_NAME
            metric_text = (
                f"{label}, {window_label}{annualised}, {basis_phrase} of fees, {currency}: "
                f"{value:.2%} ({len(pointers)} {returns_label})"
            )
        records.append(
            Record(
                record_id=variable_id,
                entity_ref=entity_ref,
                period=period,
                section=section,
                text=metric_text,
                evidence=tuple(pointers),
            )
        )

    documents = tuple(
        Document(stable_id=source_id, path=path) for source_id, path in documents_by_id.items()
    )
    return Store(records=tuple(records), documents=documents)
