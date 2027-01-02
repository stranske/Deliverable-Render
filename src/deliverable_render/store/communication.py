"""Explicit rendering profile for validated communication-synthesis stores.

The semantic validator checks references and evidence provenance. Rendering also
needs document paths and page-level citations, supplied here without inference.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path, PureWindowsPath
from typing import Any

from deliverable_render.store import (
    Document,
    EvidencePointer,
    FundInfo,
    Gap,
    Record,
    Store,
    StoreValidationError,
    StructuredStore,
    Theme,
)
from deliverable_render.store.metric_facts import _sha256_hex_for_path
from deliverable_render.store.validate import project_evidence, validate_store_bytes

_CONTENT_HASH_SOURCE_ID = re.compile(r"^[0-9a-fA-F]{64}$")


class CommunicationRenderError(StoreValidationError):
    """A valid synthesis store lacks explicit data required for rendering."""


def _text(value: Any, location: str, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise CommunicationRenderError(f"{location} must be a nonempty string")
    return value


def _validate_document_paths(paths: object, document_root: Path | None = None) -> dict[str, str]:
    """Copy and validate the explicit source-ID-to-path mapping."""
    if not isinstance(paths, dict):
        raise CommunicationRenderError("document-path mapping must be a JSON object")
    root = document_root.resolve() if document_root is not None else None
    validated: dict[str, str] = {}
    for raw_key, raw_value in paths.items():
        key = _text(raw_key, "document-path mapping key")
        value = _text(raw_value, f"document-path mapping for {key!r}")
        if Path(value).is_absolute() or PureWindowsPath(value).is_absolute():
            validated[key] = value
        elif root is not None:
            if PureWindowsPath(value).drive or PureWindowsPath(value).root:
                raise CommunicationRenderError(
                    f"document-path mapping for {key!r} resolves outside document root"
                )
            resolved = (root / value).resolve()
            if resolved == root or not resolved.is_relative_to(root):
                raise CommunicationRenderError(
                    f"document-path mapping for {key!r} resolves outside document root"
                )
            validated[key] = str(resolved)
        else:
            raise CommunicationRenderError(
                f"document-path mapping for {key!r} must be an absolute local path"
            )
    return validated


def _verify_versioned_document_digests(
    paths: dict[str, str], file_hash_cache: dict[str, str]
) -> None:
    """Refuse a content-addressed map when a present local file's bytes disagree."""
    for source_id, path in paths.items():
        if not _CONTENT_HASH_SOURCE_ID.fullmatch(source_id):
            continue
        file_path = Path(path)
        if not file_path.is_file():
            continue
        try:
            file_digest = _sha256_hex_for_path(path, file_hash_cache)
        except OSError:
            continue
        if file_digest.lower() != source_id.lower():
            raise CommunicationRenderError(
                f"document-path mapping for {source_id!r}: file at {path!r} has digest "
                f"{file_digest!r}, expected source_id {source_id!r}"
            )


def load_profile_bytes(
    store_bytes: bytes, paths_path: Path, document_root: Path | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate raw store bytes and load the separate, explicit document-path map."""
    report, data = validate_store_bytes(store_bytes)
    if not report.valid or data is None:
        first = report.issues[0]
        raise CommunicationRenderError(f"store validation: {first.path}: {first.message}")
    try:
        paths = json.loads(paths_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommunicationRenderError(f"document-path mapping: {exc}") from exc
    return data, _validate_document_paths(paths, document_root=document_root)


def load_profile(
    store_path: Path, paths_path: Path, document_root: Path | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate the source and load its separate, explicit document-path map."""
    try:
        store_bytes = store_path.read_bytes()
    except OSError as exc:
        raise CommunicationRenderError(
            f"store validation: : cannot read JSON store: {exc}"
        ) from exc
    return load_profile_bytes(store_bytes, paths_path, document_root=document_root)


def _evidence(
    pointer: dict[str, Any],
    fact_ref: str,
    known: set[str],
    *,
    upstream_fact_ref: bool = False,
) -> EvidencePointer:
    try:
        projected = project_evidence(
            pointer, fact_ref=fact_ref, upstream_fact_ref=upstream_fact_ref
        )
    except ValueError as exc:
        raise CommunicationRenderError(f"{fact_ref}: {exc}") from exc
    source = _text(projected["source_id"], f"{fact_ref} source_id")
    if source not in known:
        raise CommunicationRenderError(f"{fact_ref}: source {source!r} is not a declared document")
    locator = projected.get("locator", {})
    if not isinstance(locator, dict):
        raise CommunicationRenderError(f"{fact_ref}/locator: expected an object")
    page = locator.get("page")
    native = pointer.get("schema_version") == "evidence-object/v1"
    minimum_page = 0 if native else 1
    if type(page) is not int or page < minimum_page:
        page_rule = "nonnegative zero-based" if native else "positive one-based"
        raise CommunicationRenderError(f"{fact_ref}: {page_rule} evidence page required")
    excerpt = projected.get("excerpt")
    if excerpt is not None and not isinstance(excerpt, str):
        raise CommunicationRenderError(f"{fact_ref}: evidence excerpt must be text or null")
    # Renderers consume one-based pages; preserve the input and its native provenance.
    render_page = page + 1 if native else page
    return EvidencePointer(source, render_page, excerpt or "")


def _mention_key(period: str, text: str, evidence: tuple[EvidencePointer, ...]) -> str:
    """Hash mention content; array positions and generated fact_ref/evidence_id are excluded."""
    source = [evidence[0].stable_id, evidence[0].page] if evidence else None
    identity = json.dumps([period, text, source], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]


def _adapt_fund(data: dict[str, Any]) -> FundInfo | None:
    raw_fund = data.get("fund")
    if raw_fund is None:
        return None
    if not isinstance(raw_fund, dict):
        raise CommunicationRenderError("fund must be an object")
    raw_name = raw_fund.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        return None
    raw_manager = raw_fund.get("manager")
    manager = raw_manager if isinstance(raw_manager, str) and raw_manager.strip() else None
    return FundInfo(name=raw_name, manager=manager)


def _adapt_periods(data: dict[str, Any]) -> tuple[str, ...]:
    raw_periods = data.get("periods")
    if raw_periods is None:
        return ()
    if not isinstance(raw_periods, list):
        raise CommunicationRenderError("periods must be an array")
    seen: set[str] = set()
    indexed: list[tuple[tuple[int, float, int], str]] = []
    for index, raw in enumerate(raw_periods):
        if not isinstance(raw, dict):
            raise CommunicationRenderError(f"periods[{index}] must be an object")
        period_id = _text(raw.get("id"), f"periods[{index}].id")
        if period_id in seen:
            raise CommunicationRenderError(f"duplicate period ID {period_id!r}")
        seen.add(period_id)
        sort_value = raw.get("sort")
        if isinstance(sort_value, (int, float)) and not isinstance(sort_value, bool):
            sort_key = (0, float(sort_value), index)
        else:
            sort_key = (1, 0.0, index)
        indexed.append((sort_key, period_id))
    indexed.sort(key=lambda item: item[0])
    return tuple(period_id for _, period_id in indexed)


def _adapt_themes(data: dict[str, Any]) -> tuple[Theme, ...]:
    raw_themes = data.get("themes")
    if raw_themes is None:
        return ()
    if not isinstance(raw_themes, list):
        raise CommunicationRenderError("themes must be an array")
    themes: list[Theme] = []
    for index, raw in enumerate(raw_themes):
        if not isinstance(raw, dict):
            raise CommunicationRenderError(f"themes[{index}] must be an object")
        consumed: set[str] = set()

        raw_id = raw.get("id")
        theme_id: str | None = None
        if raw_id is None or (isinstance(raw_id, str) and not raw_id.strip()):
            if "id" in raw:
                consumed.add("id")
        elif isinstance(raw_id, str):
            theme_id = raw_id
            consumed.add("id")

        raw_name = raw.get("name")
        name = ""
        if raw_name is None:
            if "name" in raw:
                consumed.add("name")
        elif isinstance(raw_name, str):
            name = raw_name
            consumed.add("name")

        description = ""
        for desc_key in ("desc", "description"):
            if desc_key in raw:
                raw_desc = raw[desc_key]
                if raw_desc is None:
                    consumed.add(desc_key)
                elif isinstance(raw_desc, str):
                    description = raw_desc
                    consumed.add(desc_key)
                    break

        raw_periods = raw.get("periods", [])
        theme_periods: list[str] = []
        if isinstance(raw_periods, list):
            if "periods" in raw:
                consumed.add("periods")
            for period_index, period in enumerate(raw_periods):
                theme_periods.append(_text(period, f"themes[{index}].periods[{period_index}]"))
        else:
            raise CommunicationRenderError(f"themes[{index}].periods must be an array")

        extra = {key: value for key, value in raw.items() if key not in consumed}
        themes.append(
            Theme(
                name=name,
                description=description,
                periods=tuple(theme_periods),
                theme_id=theme_id,
                extra=extra,
            )
        )
    return tuple(themes)


def _adapt_gaps(data: dict[str, Any]) -> tuple[Gap, ...]:
    raw_gaps = data.get("gaps")
    if raw_gaps is None:
        return ()
    if not isinstance(raw_gaps, list):
        raise CommunicationRenderError("gaps must be an array")
    gaps: list[Gap] = []
    for index, raw in enumerate(raw_gaps):
        if not isinstance(raw, dict):
            raise CommunicationRenderError(f"gaps[{index}] must be an object")
        gaps.append(Gap(attributes=raw))
    return tuple(gaps)


def adapt_store(
    data: dict[str, Any], paths: dict[str, str], document_root: Path | None = None
) -> Store:
    """Project validated synthesis entries into existing HTML/PPTX input types."""
    upstream_fact_ref = False
    if "schema_version" in data:
        schema_version = data["schema_version"]
        if schema_version == "render-store/v1":
            upstream_fact_ref = True
        else:
            raise CommunicationRenderError(
                f"unsupported schema_version {schema_version!r}; expected 'render-store/v1'"
            )
    paths = _validate_document_paths(paths, document_root=document_root)
    if upstream_fact_ref:
        _verify_versioned_document_digests(paths, {})
    documents: list[Document] = []
    known: set[str] = set()
    for index, raw in enumerate(data["documents"]):
        identity_field = "stable_id" if "stable_id" in raw else "name"
        source = _text(raw.get(identity_field), f"documents[{index}].{identity_field}")
        if source in known:
            raise CommunicationRenderError(f"duplicate document identity {source!r}")
        known.add(source)
        if source not in paths:
            raise CommunicationRenderError(f"document-path mapping missing for {source!r}")
        documents.append(Document(source, paths[source]))

    records: list[Record] = []
    locations: dict[str, str] = {}

    def add(record: Record, location: str) -> None:
        previous = locations.setdefault(record.record_id, location)
        if previous != location:
            raise CommunicationRenderError(
                f"record ID collision {record.record_id!r}: {previous} and {location} "
                "resolve to the same identity"
            )
        records.append(record)

    for entry_index, entry in enumerate(data["entries"]):
        entry_id = _text(entry.get("id"), f"entries[{entry_index}].id")
        section = _text(entry.get("name") or entry_id, f"entries[{entry_index}].name")
        mentions = entry.get("mentions", [])
        if not isinstance(mentions, list):
            raise CommunicationRenderError(f"entries[{entry_index}].mentions must be an array")
        for mention_index, mention in enumerate(mentions):
            if not isinstance(mention, dict):
                raise CommunicationRenderError("mention must be an object")
            if "entry_id" in mention and mention["entry_id"] != entry_id:
                raise CommunicationRenderError(
                    f"entries[{entry_index}].mentions[{mention_index}] names another entry"
                )
            fact_ref = f"entries/{entry_id}/mentions/{mention_index}"
            pointer = mention.get("src")
            evidence = (
                (_evidence(pointer, fact_ref, known, upstream_fact_ref=upstream_fact_ref),)
                if isinstance(pointer, dict)
                else ()
            )
            text = _text(mention.get("text", ""), f"{fact_ref}.text", allow_empty=True)
            if text.strip() or evidence:
                period = _text(mention.get("q"), f"{fact_ref}.q")
                add(
                    Record(
                        record_id=f"{entry_id}/mention/{_mention_key(period, text, evidence)}",
                        entity_ref=entry_id,
                        period=period,
                        section=section,
                        text=text,
                        evidence=evidence,
                    ),
                    f"entries[{entry_index}].mentions[{mention_index}]",
                )
        thesis = entry.get("thesis")
        if isinstance(thesis, str) and thesis.strip():
            period = entry.get("last") or entry.get("first")
            add(
                Record(
                    f"{entry_id}/thesis",
                    entry_id,
                    _text(period, f"entries[{entry_index}] thesis period"),
                    section,
                    thesis,
                ),
                f"entries[{entry_index}].thesis",
            )
        publication = entry.get("pub")
        if isinstance(publication, dict):
            detail = publication.get("detail")
            if not isinstance(detail, str) or not detail.strip():
                detail = publication.get("state")
            fact_ref = f"entries/{entry_id}/pub"
            pointer = publication.get("src")
            if isinstance(detail, str) and detail.strip():
                evidence = (
                    (_evidence(pointer, fact_ref, known, upstream_fact_ref=upstream_fact_ref),)
                    if isinstance(pointer, dict)
                    else ()
                )
                add(
                    Record(
                        f"{entry_id}/publication",
                        entry_id,
                        _text(entry.get("last") or entry.get("first"), f"{fact_ref} period"),
                        section,
                        _text(detail, f"{fact_ref} detail"),
                        evidence,
                    ),
                    f"entries[{entry_index}].pub",
                )
            elif isinstance(pointer, dict):
                _text(detail, f"{fact_ref} detail")
    if not records:
        raise CommunicationRenderError("communication store has no renderable entry text")
    return Store(
        tuple(records),
        tuple(documents),
        fund=_adapt_fund(data),
        periods=_adapt_periods(data),
        themes=_adapt_themes(data),
        gaps=_adapt_gaps(data),
    )


def adapt_profile(store_path: Path, paths_path: Path, document_root: Path | None = None) -> Store:
    """Validate and adapt a communication-synthesis file for HTML/PPTX renderers."""
    data, paths = load_profile(store_path, paths_path, document_root=document_root)
    return adapt_store(data, paths, document_root=document_root)


_SIGN = r"[-\u2212]"
_CURRENCY = r"(?:[$€£¥]|(?:\b(?:USD|EUR|GBP|JPY)\s*))"
_MONETARY_FIGURE = re.compile(
    rf"(?:(?P<sign_before>{_SIGN})\s*)?"
    rf"(?P<currency>{_CURRENCY})"
    rf"(?:(?P<sign_after_currency>{_SIGN})(?=\d))?"
    rf"(?P<amount>\d+(?:,\d{{3}})*(?:\.\d+)?)"
    rf"(?:\s*(?P<suffix>(?:thousand|million|billion|trillion|bn|mn|mm|[KMBT])))?\b",
    re.IGNORECASE,
)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip()).casefold()


def _leading_minus_is_sign(text: str, sign_start: int) -> bool:
    if sign_start <= 0:
        return True
    previous = text[sign_start - 1]
    if previous.isalnum():
        return False
    return previous.upper() not in "KMBT"


def _canonical_monetary_figure(
    *,
    currency: str,
    amount: str,
    suffix: str | None,
    negative: bool,
) -> str:
    cur = re.sub(r"\s+", " ", currency.strip()).upper()
    amt = amount
    sfx = suffix.upper() if suffix else ""
    combined = f"{amt}{sfx}" if sfx else amt
    combined = re.sub(r"(\d)\s+([KMBT]|BN|MN|MM)$", r"\1\2", combined.upper())
    if cur in {"$", "€", "£", "¥"}:
        base = f"{cur}{combined}"
        return f"-{base}" if negative else base
    code = cur.rstrip()
    if negative:
        return f"{code} -{combined}"
    return f"{code} {combined}"


def _extract_monetary_figures(text: str) -> set[str]:
    figures: set[str] = set()
    for match in _MONETARY_FIGURE.finditer(text):
        negative = bool(match.group("sign_after_currency"))
        sign_before = match.group("sign_before")
        if sign_before:
            gap = text[match.end("sign_before") : match.start("currency")]
            if not gap and _leading_minus_is_sign(text, match.start("sign_before")):
                negative = True
        figures.add(
            _canonical_monetary_figure(
                currency=match.group("currency"),
                amount=match.group("amount"),
                suffix=match.group("suffix"),
                negative=negative,
            )
        )
    return figures


def _normalize_record_ref(value: Any, location: str) -> str:
    raw = _text(value, location).strip()
    if raw.startswith("record:"):
        record_id = raw.removeprefix("record:")
        if not record_id.strip():
            raise CommunicationRenderError(f"{location} must name a record ID after 'record:'")
        return record_id
    return raw


def _extract_row_record_ids(row: dict[str, Any], location: str) -> tuple[str, ...]:
    cited: list[str] = []
    if "source" in row:
        cited.append(_normalize_record_ref(row["source"], f"{location}.source"))
    if "record_ids" in row:
        raw_ids = row["record_ids"]
        if not isinstance(raw_ids, list):
            raise CommunicationRenderError(f"{location}.record_ids must be an array")
        for item_index, item in enumerate(raw_ids):
            cited.append(_normalize_record_ref(item, f"{location}.record_ids[{item_index}]"))
    return tuple(cited)


def _verify_overlay_store_digest(overlay: dict[str, Any], store_sha256: str | None) -> bool:
    if "store_sha256" not in overlay:
        return False
    raw_digest = _text(overlay["store_sha256"], "memo store_sha256").strip()
    expected = raw_digest.removeprefix("sha256:").lower()
    if not expected:
        raise CommunicationRenderError("memo store_sha256 must be a nonempty string")
    if store_sha256 is None:
        raise CommunicationRenderError(
            "memo overlay pins store_sha256, but no store digest was provided for verification"
        )
    actual = store_sha256.strip().removeprefix("sha256:").lower()
    if expected != actual:
        raise CommunicationRenderError(
            f"memo overlay store_sha256 {raw_digest!r} does not match store digest {actual!r}"
        )
    return True


def _matching_section_records(
    render_store: Store, canonical_section: str, period_current: str
) -> tuple[Record, ...]:
    target = _normalize_text(canonical_section)
    matched = tuple(
        record
        for record in render_store.records
        if _normalize_text(record.entity_ref) == target or _normalize_text(record.section) == target
    )
    if not matched:
        return ()
    current_period_matches = tuple(record for record in matched if record.period == period_current)
    return current_period_matches or matched


def _row_divergence_warning(
    location: str,
    canonical_section: str,
    current_text: str,
    records: tuple[Record, ...],
) -> str | None:
    nonempty_records = tuple(record for record in records if record.text.strip())
    if not nonempty_records:
        return None
    row_figures = _extract_monetary_figures(current_text)
    store_figures: set[str] = set()
    for record in nonempty_records:
        store_figures.update(_extract_monetary_figures(record.text))
    row_text = _normalize_text(current_text)

    if row_figures:
        if not row_figures.issubset(store_figures):
            store_display = ", ".join(sorted(store_figures)) if store_figures else "none"
            row_display = ", ".join(sorted(row_figures))
            return (
                f"{location} ({canonical_section!r}): current_text monetary figures "
                f"[{row_display}] diverge from store records [{store_display}]"
            )
        return None

    if store_figures:
        nonmonetary_texts = [
            _normalize_text(record.text)
            for record in nonempty_records
            if not _extract_monetary_figures(record.text)
        ]
        if row_text and any(
            row_text == text or (len(row_text) >= 4 and (row_text in text or text in row_text))
            for text in nonmonetary_texts
        ):
            return None
        store_display = ", ".join(sorted(store_figures))
        return (
            f"{location} ({canonical_section!r}): current_text omits store monetary figures "
            f"[{store_display}]"
        )

    record_texts = [_normalize_text(record.text) for record in nonempty_records]
    if row_text and any(
        row_text == text or (len(row_text) >= 4 and (row_text in text or text in row_text))
        for text in record_texts
    ):
        return None
    return (
        f"{location} ({canonical_section!r}): current_text diverges from matching store record text"
    )


def _verify_and_diagnose_overlay_rows(
    overlay: dict[str, Any],
    *,
    period_current: str,
    store_pinned: bool,
    render_store: Store | None,
    warnings: list[str] | None,
) -> None:
    records_by_id = (
        {record.record_id: record for record in render_store.records}
        if render_store is not None
        else {}
    )
    rows: list[tuple[str, dict[str, Any]]] = []
    for index, raw in enumerate(overlay.get("changes", [])):
        rows.append((f"changes[{index}]", raw))
    for index, raw in enumerate(overlay.get("continuity", [])):
        rows.append((f"continuity[{index}]", raw))

    pinned_rows = 0
    unpinned_locations: list[str] = []
    divergence_warnings: list[str] = []

    for location, row in rows:
        cited_ids = _extract_row_record_ids(row, location)
        if cited_ids:
            if render_store is None:
                raise CommunicationRenderError(
                    f"{location}: memo overlay cites store records, "
                    "but no adapted store was provided for verification"
                )
            for record_id in cited_ids:
                if record_id not in records_by_id:
                    raise CommunicationRenderError(
                        f"{location}: cited record {record_id!r} is absent from render store"
                    )
            pinned_rows += 1
        else:
            unpinned_locations.append(location)

        if warnings is not None and render_store is not None:
            comparison_records = (
                tuple(records_by_id[record_id] for record_id in cited_ids)
                if cited_ids
                else _matching_section_records(
                    render_store, row["canonical_section"], period_current
                )
            )
            if comparison_records:
                divergence = _row_divergence_warning(
                    location, row["canonical_section"], row["current_text"], comparison_records
                )
                if divergence is not None:
                    divergence_warnings.append(divergence)

    if warnings is not None:
        if not store_pinned:
            if not rows or pinned_rows == 0:
                warnings.append(
                    "memo overlay is unpinned: missing store_sha256 and row record_ids/source"
                )
            elif unpinned_locations:
                missing = ", ".join(unpinned_locations)
                warnings.append(
                    "memo overlay is unpinned: missing store_sha256 and row "
                    f"record_ids/source on {missing}"
                )
        warnings.extend(divergence_warnings)


def adapt_memo(
    data: dict[str, Any],
    overlay_path: Path,
    *,
    store_sha256: str | None = None,
    render_store: Store | None = None,
    warnings: list[str] | None = None,
) -> StructuredStore:
    """Use reviewed memo rows and period IDs; never infer change materiality."""
    try:
        overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommunicationRenderError(f"memo overlay: {exc}") from exc
    if not isinstance(overlay, dict):
        raise CommunicationRenderError("memo overlay must be a JSON object")
    store_pinned = _verify_overlay_store_digest(overlay, store_sha256)
    period_ids = {period.get("id") for period in data["periods"]}
    current = _text(overlay.get("period_current"), "memo period_current")
    prior = _text(overlay.get("period_prior"), "memo period_prior")
    if current == prior or current not in period_ids or prior not in period_ids:
        raise CommunicationRenderError(
            "memo period_current and period_prior must be distinct store period IDs"
        )
    entity = _text(data["fund"].get("name"), "fund.name")
    memo = StructuredStore.from_dict(
        {
            "entity_ref": entity,
            "period_current": current,
            "period_prior": prior,
            "changes": overlay.get("changes"),
            "continuity": overlay.get("continuity", []),
        }
    )
    for row in memo.changes:
        if row.tier not in {"T1", "T2", "T3"}:
            raise CommunicationRenderError(f"memo change tier {row.tier!r} is unsupported")
    _verify_and_diagnose_overlay_rows(
        overlay,
        period_current=current,
        store_pinned=store_pinned,
        render_store=render_store,
        warnings=warnings,
    )
    return memo
