"""Explicit rendering profile for validated communication-synthesis stores.

The semantic validator checks references and evidence provenance. Rendering also
needs document paths and page-level citations, supplied here without inference.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PureWindowsPath
from typing import Any

from deliverable_render.store import (
    Document,
    EvidencePointer,
    Record,
    Store,
    StoreValidationError,
    StructuredStore,
)
from deliverable_render.store.validate import project_evidence, validate_store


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


def load_profile(
    store_path: Path, paths_path: Path, document_root: Path | None = None
) -> tuple[dict[str, Any], dict[str, str]]:
    """Validate the source and load its separate, explicit document-path map."""
    report = validate_store(store_path)
    if not report.valid:
        first = report.issues[0]
        raise CommunicationRenderError(f"store validation: {first.path}: {first.message}")
    data = json.loads(store_path.read_text(encoding="utf-8"))
    try:
        paths = json.loads(paths_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommunicationRenderError(f"document-path mapping: {exc}") from exc
    return data, _validate_document_paths(paths, document_root=document_root)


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
        if isinstance(publication, dict) and "src" in publication:
            detail = publication.get("detail")
            if not isinstance(detail, str) or not detail.strip():
                detail = publication.get("state")
            fact_ref = f"entries/{entry_id}/pub"
            add(
                Record(
                    f"{entry_id}/publication",
                    entry_id,
                    _text(entry.get("last") or entry.get("first"), f"{fact_ref} period"),
                    section,
                    _text(detail, f"{fact_ref} detail"),
                    (
                        _evidence(
                            publication["src"], fact_ref, known, upstream_fact_ref=upstream_fact_ref
                        ),
                    ),
                ),
                f"entries[{entry_index}].pub",
            )
    if not records:
        raise CommunicationRenderError("communication store has no renderable entry text")
    return Store(tuple(records), tuple(documents))


def adapt_profile(store_path: Path, paths_path: Path, document_root: Path | None = None) -> Store:
    """Validate and adapt a communication-synthesis file for HTML/PPTX renderers."""
    data, paths = load_profile(store_path, paths_path, document_root=document_root)
    return adapt_store(data, paths, document_root=document_root)


def adapt_memo(data: dict[str, Any], overlay_path: Path) -> StructuredStore:
    """Use reviewed memo rows and period IDs; never infer change materiality."""
    try:
        overlay = json.loads(overlay_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise CommunicationRenderError(f"memo overlay: {exc}") from exc
    if not isinstance(overlay, dict):
        raise CommunicationRenderError("memo overlay must be a JSON object")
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
    return memo
