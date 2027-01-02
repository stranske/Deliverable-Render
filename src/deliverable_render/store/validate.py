"""Read-only semantic validation of the communication-synthesis store."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator  # type: ignore[import-untyped]

from .schema import ARRAY_FIELDS, MONETARY_FIELDS, REQUIRED_TOP_LEVEL, evidence_schema

_MONEY_REMNANT = re.compile(r"^\$?B$", re.IGNORECASE)
_EXPLICIT_MONEY_REMNANT = re.compile(r"\$B\b", re.IGNORECASE)
_MONEY_CONTEXT = re.compile(
    r"\b(?:assets?|aum|valuation|capital|size|amount|market value|worth)"
    r"\s*(?:of|at|:|=)?\s*\$?B\b",
    re.IGNORECASE,
)
_CONTENT_HASH_SOURCE_ID = re.compile(r"^[0-9a-fA-F]{64}$")
_SHA256_HEX = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    path: str
    message: str


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.issues

    def fail(self, code: str, path: str, message: str) -> None:
        self.issues.append(ValidationIssue(code, path, message))


def _path(base: str, part: str | int) -> str:
    return base + "/" + str(part).replace("~", "~0").replace("/", "~1")


def _objects(value: Any, path: str, report: ValidationReport) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        report.fail("type", path, "expected an array")
        return []
    objects = []
    for index, item in enumerate(value):
        if isinstance(item, dict):
            objects.append(item)
        else:
            report.fail("type", _path(path, index), "expected an object")
            objects.append({})  # retain the original index for subsequent diagnostics
    return objects


def _ids(items: list[dict[str, Any]], path: str, report: ValidationReport) -> set[str]:
    found: set[str] = set()
    for index, item in enumerate(items):
        ident = item.get("id")
        item_path = _path(_path(path, index), "id")
        if not isinstance(ident, str) or not ident.strip():
            report.fail("id", item_path, "expected a nonempty string ID")
        elif ident in found:
            report.fail("duplicate-id", item_path, f"duplicate ID {ident!r}")
        else:
            found.add(ident)
    return found


def _document_identities(
    items: list[dict[str, Any]], path: str, report: ValidationReport
) -> set[str]:
    """Validate render-facing identities and collect them for evidence references."""
    identities: set[str] = set()
    for index, item in enumerate(items):
        identity_field = "stable_id" if "stable_id" in item else "name"
        identity = item.get(identity_field)
        identity_path = _path(_path(path, index), identity_field)
        if not isinstance(identity, str) or not identity.strip():
            report.fail(
                "invalid-document-identity", identity_path, "expected a nonempty string identity"
            )
        elif identity in identities:
            report.fail(
                "duplicate-document-identity",
                identity_path,
                f"duplicate document identity {identity!r}",
            )
        else:
            identities.add(identity)
    return identities


def _reference(
    value: Any, targets: set[str], path: str, collection: str, report: ValidationReport
) -> None:
    if not isinstance(value, str) or value not in targets:
        report.fail("orphan-reference", path, f"{value!r} does not resolve in {collection}")


def _reject_nonfinite(value: str) -> None:
    raise ValueError(f"invalid JSON numeric constant: {value}")


class EvidencePageConflictError(ValueError):
    """Native page anchors disagree; neither may be chosen for publication."""


class EvidenceDigestConflictError(ValueError):
    """Optional document_ref.sha256 disagrees with a content-addressed source_id."""


def _integral_page_anchor(value: Any) -> int | None:
    if type(value) is bool:
        return None
    if type(value) is int:
        return value
    if type(value) is float and value.is_integer():
        return int(value)
    return None


def _validate_native_page_agreement(pointer: dict[str, Any]) -> None:
    locator = pointer.get("locator")
    document_ref = pointer.get("document_ref")
    if not isinstance(locator, dict) or not isinstance(document_ref, dict):
        return
    page = locator.get("page")
    document_page = document_ref.get("page")
    page_anchor = _integral_page_anchor(page)
    document_page_anchor = _integral_page_anchor(document_page)
    if (
        page_anchor is not None
        and document_page_anchor is not None
        and page_anchor != document_page_anchor
    ):
        raise EvidencePageConflictError(
            f"locator.page={page} conflicts with document_ref.page={document_page}"
        )


def _validate_native_digest_agreement(pointer: dict[str, Any]) -> None:
    source_id = pointer.get("source_id")
    if not isinstance(source_id, str) or not _CONTENT_HASH_SOURCE_ID.fullmatch(source_id):
        return
    document_ref = pointer.get("document_ref")
    if not isinstance(document_ref, dict):
        return
    document_sha = document_ref.get("sha256")
    if not isinstance(document_sha, str) or not _SHA256_HEX.fullmatch(document_sha):
        return
    if source_id.lower() != document_sha.lower():
        raise EvidenceDigestConflictError(
            f"source_id={source_id} conflicts with document_ref.sha256={document_sha}"
        )


def project_evidence(
    pointer: dict[str, Any], *, fact_ref: str, upstream_fact_ref: bool = False
) -> dict[str, Any]:
    """Project an explicit pointer without inventing extraction method or excerpt."""
    if pointer.get("schema_version") == "evidence-object/v1":
        native = dict(pointer)
        if upstream_fact_ref:
            native_fact_ref = native.get("fact_ref")
            if not isinstance(native_fact_ref, str) or not native_fact_ref.strip():
                raise ValueError("fact_ref must be a nonempty string")
        elif native.get("fact_ref") != fact_ref:
            raise ValueError("fact_ref does not match the enclosing store location")
        _validate_native_page_agreement(native)
        _validate_native_digest_agreement(native)
        return native
    source_id = pointer.get("source_id", pointer.get("stable_id"))
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("source_id/stable_id is required")
    if "method" not in pointer:
        raise ValueError("method is required; extraction provenance cannot be inferred")
    if "excerpt" not in pointer and "quote" not in pointer:
        raise ValueError("excerpt/quote is required (explicit null is allowed)")
    excerpt = pointer.get("excerpt", pointer.get("quote"))
    identity = json.dumps([source_id, fact_ref, excerpt], ensure_ascii=False, sort_keys=True)
    projected: dict[str, Any] = {
        "schema_version": "evidence-object/v1",
        "evidence_id": pointer.get(
            "evidence_id", "sha256:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
        ),
        "fact_ref": fact_ref,
        "source_id": source_id,
        "method": pointer["method"],
        "excerpt": excerpt,
    }
    if "confidence" in pointer:
        projected["confidence"] = pointer["confidence"]
    if "entity_ref" in pointer:
        projected["entity_ref"] = pointer["entity_ref"]
    if "locator" in pointer:
        locator = dict(pointer["locator"])
        if "page" in pointer:
            locator.setdefault("page", pointer["page"])
        projected["locator"] = locator
    elif "page" in pointer:
        projected["locator"] = {"page": pointer["page"]}
    return projected


def _validate_pointer(
    pointer: Any,
    path: str,
    fact_ref: str,
    validator: Draft202012Validator,
    document_ids: set[str],
    report: ValidationReport,
    *,
    upstream_fact_ref: bool = False,
) -> None:
    if not isinstance(pointer, dict):
        report.fail(
            "evidence-projection",
            path,
            "source pointer must include method and excerpt; a bare document ID cannot project",
        )
        return
    try:
        projected = project_evidence(
            pointer, fact_ref=fact_ref, upstream_fact_ref=upstream_fact_ref
        )
    except EvidencePageConflictError as exc:
        report.fail("evidence-page-conflict", _path(_path(path, "locator"), "page"), str(exc))
        return
    except EvidenceDigestConflictError as exc:
        report.fail(
            "evidence-digest-conflict",
            _path(_path(path, "document_ref"), "sha256"),
            str(exc),
        )
        return
    except (TypeError, ValueError) as exc:
        report.fail("evidence-projection", path, str(exc))
        return
    for error in sorted(validator.iter_errors(projected), key=lambda e: str(e.absolute_path)):
        location = path
        for part in error.absolute_path:
            location = _path(location, part)
        report.fail("evidence-schema", location, error.message)
    locator = projected.get("locator", {})
    if not isinstance(locator, dict):
        # Schema validation already reported the type error at the locator path.
        return
    page = locator.get("page")
    native = pointer.get("schema_version") == "evidence-object/v1"
    minimum_page = 0 if native else 1
    if type(page) is not int or page < minimum_page:
        page_path = (
            _path(_path(path, "locator"), "page")
            if isinstance(pointer.get("locator"), dict)
            else _path(path, "page")
        )
        report.fail(
            "invalid-evidence-page",
            page_path,
            (
                "nonnegative zero-based evidence page required"
                if native
                else "positive one-based evidence page required"
            ),
        )
    _reference(
        projected.get("source_id"),
        document_ids,
        _path(path, "source_id"),
        "documents",
        report,
    )


def _check_money(value: Any, path: str, report: ValidationReport, key: str = "") -> None:
    if isinstance(value, dict):
        for name, child in value.items():
            _check_money(child, _path(path, name), report, name)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _check_money(child, _path(path, index), report, key)
    elif isinstance(value, str) and (
        _EXPLICIT_MONEY_REMNANT.search(value)
        or (key.lower() in MONETARY_FIELDS and _MONEY_REMNANT.fullmatch(value.strip()))
        or (
            key.lower() in {"text", "note", "thesis", "desc", "detail"}
            and _MONEY_CONTEXT.search(value)
        )
    ):
        report.fail(
            "currency-remnant",
            path,
            "suspected dollar-substitution corruption: bare magnitude without a number",
        )


def _validate_store_object(data: dict[str, Any], report: ValidationReport) -> None:
    upstream_fact_ref = False
    if "schema_version" in data:
        schema_version = data["schema_version"]
        if schema_version == "render-store/v1":
            upstream_fact_ref = True
        else:
            report.fail(
                "schema-version",
                "/schema_version",
                f"unsupported schema_version {schema_version!r}; expected 'render-store/v1'",
            )
            return
    for name in REQUIRED_TOP_LEVEL:
        if name not in data:
            report.fail("missing", _path("", name), "required store field is absent")
    if not isinstance(data.get("fund"), dict):
        report.fail("type", "/fund", "expected an object")
    sections = {
        name: _objects(data[name], _path("", name), report) for name in ARRAY_FIELDS if name in data
    }
    entry_ids = _ids(sections.get("entries", []), "/entries", report)
    period_ids = _ids(sections.get("periods", []), "/periods", report)
    document_ids = _document_identities(sections.get("documents", []), "/documents", report)
    validator = Draft202012Validator(evidence_schema())

    has_renderable_content = False
    for entry_index, entry in enumerate(sections.get("entries", [])):
        entry_path = _path("/entries", entry_index)
        entry_id = entry.get("id")
        entry_name = entry.get("name")
        # The adapter falls back to the entry ID for a falsey name.
        if entry_name and (not isinstance(entry_name, str) or not entry_name.strip()):
            report.fail(
                "invalid-entry-name", _path(entry_path, "name"), "expected a nonempty string"
            )
        mentions = entry.get("mentions", [])
        for mention_index, mention in enumerate(
            _objects(mentions, _path(entry_path, "mentions"), report)
        ):
            mention_path = _path(_path(entry_path, "mentions"), mention_index)
            # The documented producer nests mentions in entries. Its q names a period;
            # explicit entry_id, if supplied, names an entry.
            _reference(mention.get("q"), period_ids, _path(mention_path, "q"), "periods", report)
            if "entry_id" in mention:
                mention_entry_id = mention["entry_id"]
                _reference(
                    mention_entry_id,
                    entry_ids,
                    _path(mention_path, "entry_id"),
                    "entries",
                    report,
                )
                if mention_entry_id != entry_id:
                    report.fail(
                        "cross-entry-mention",
                        _path(mention_path, "entry_id"),
                        (
                            f"mention entry_id '{mention_entry_id}' names another entry; "
                            f"enclosing entry id is '{entry_id}'"
                        ),
                    )
            if "src" in mention:
                _validate_pointer(
                    mention["src"],
                    _path(mention_path, "src"),
                    f"entries/{entry_id}/mentions/{mention_index}",
                    validator,
                    document_ids,
                    report,
                    upstream_fact_ref=upstream_fact_ref,
                )
            text = mention.get("text", "")
            if not isinstance(text, str):
                report.fail(
                    "invalid-mention-text", _path(mention_path, "text"), "expected a string"
                )
            if (isinstance(text, str) and text.strip()) or isinstance(mention.get("src"), dict):
                has_renderable_content = True
        publication = entry.get("pub")
        pub_has_content = False
        if isinstance(publication, dict):
            detail = publication.get("detail")
            state = publication.get("state")
            has_detail = isinstance(detail, str) and bool(detail.strip())
            has_state = isinstance(state, str) and bool(state.strip())
            pub_has_content = has_detail or has_state
            if "src" in publication:
                _validate_pointer(
                    publication["src"],
                    _path(_path(entry_path, "pub"), "src"),
                    f"entries/{entry_id}/pub",
                    validator,
                    document_ids,
                    report,
                    upstream_fact_ref=upstream_fact_ref,
                )
                if not pub_has_content:
                    pub_path = _path(entry_path, "pub")
                    if "state" in publication:
                        pub_path = _path(pub_path, "state")
                    elif "detail" in publication:
                        pub_path = _path(pub_path, "detail")
                    report.fail(
                        "missing-pub-detail",
                        pub_path,
                        "publication with src evidence requires a nonempty detail or state string",
                    )
        for field_name in ("first", "last"):
            if entry.get(field_name) not in (None, ""):
                _reference(
                    entry[field_name],
                    period_ids,
                    _path(entry_path, field_name),
                    "periods",
                    report,
                )

        thesis = entry.get("thesis")
        has_thesis = isinstance(thesis, str) and thesis.strip()
        has_sourced_pub = isinstance(publication, dict) and "src" in publication
        has_unsourced_pub = (
            isinstance(publication, dict) and "src" not in publication and pub_has_content
        )
        if has_thesis or has_sourced_pub or has_unsourced_pub:
            has_renderable_content = True
            period_field: str | None = None
            period_token: str | None = None
            for field_name in ("last", "first"):
                value = entry.get(field_name)
                if isinstance(value, str) and value.strip() and value in period_ids:
                    period_field = field_name
                    period_token = value
                    break
            if period_token is None or period_field is None:
                fail_path = _path(entry_path, "thesis") if has_thesis else _path(entry_path, "pub")
                report.fail(
                    "missing-entry-period",
                    fail_path,
                    (
                        "entry with thesis or publication requires a resolvable first or "
                        "last period"
                    ),
                )
            else:
                _reference(
                    period_token,
                    period_ids,
                    _path(entry_path, period_field),
                    "periods",
                    report,
                )

    if not has_renderable_content:
        report.fail(
            "no-renderable-content",
            "/entries",
            "entries produce no renderable mention, thesis, or publication content",
        )

    for index, theme in enumerate(sections.get("themes", [])):
        theme_path = _path("/themes", index)
        periods = theme.get("periods", [])
        if not isinstance(periods, list):
            report.fail("type", _path(theme_path, "periods"), "expected an array")
            continue
        for period_index, period in enumerate(periods):
            _reference(
                period,
                period_ids,
                _path(_path(theme_path, "periods"), period_index),
                "periods",
                report,
            )
    _check_money(data, "", report)


def validate_store_bytes(raw_bytes: bytes) -> tuple[ValidationReport, dict[str, Any] | None]:
    """Validate raw JSON store bytes and return the report alongside the parsed object."""
    report = ValidationReport()
    try:
        data = json.loads(
            raw_bytes.decode("utf-8"),
            parse_constant=_reject_nonfinite,
        )
    except (UnicodeError, ValueError) as exc:
        report.fail("input", "", f"cannot read JSON store: {exc}")
        return report, None
    if not isinstance(data, dict):
        report.fail("type", "", "expected a top-level object")
        return report, None
    _validate_store_object(data, report)
    return report, data


def validate_store(path: Path) -> ValidationReport:
    """Validate without mutating the store or accepting syntax-only success."""
    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        report = ValidationReport()
        report.fail("input", "", f"cannot read JSON store: {exc}")
        return report
    report, _ = validate_store_bytes(raw_bytes)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a structured store without modifying it")
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    report = validate_store(args.path)
    for issue in report.issues:
        print(f"{issue.code} {issue.path or '/'}: {issue.message}")
    if report.valid:
        print("structured store valid")
    return 0 if report.valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
