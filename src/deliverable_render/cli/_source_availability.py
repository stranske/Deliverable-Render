"""Local availability checks for evidence sources cited by rendered records."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from deliverable_render.store import Store

STRICT_MISSING_CITED_MESSAGE = "strict mode rejects missing cited source files"


def distinct_cited_source_ids(store: Store) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for pointer in store.evidence:
        if pointer.stable_id not in seen:
            seen.add(pointer.stable_id)
            ordered.append(pointer.stable_id)
    return tuple(ordered)


def source_paths_for_ids(store: Store) -> dict[str, str]:
    return {document.stable_id: document.path for document in store.documents}


def missing_cited_source_files(
    store: Store,
    *,
    path_by_id: dict[str, str] | None = None,
) -> tuple[str, ...]:
    paths = source_paths_for_ids(store) if path_by_id is None else path_by_id
    missing: list[str] = []
    for source_id in distinct_cited_source_ids(store):
        path = paths.get(source_id)
        if path is None or not Path(path).is_file():
            missing.append(source_id)
    return tuple(missing)


def cited_source_counts(
    store: Store,
    *,
    path_by_id: dict[str, str] | None = None,
) -> tuple[int, int]:
    paths = source_paths_for_ids(store) if path_by_id is None else path_by_id
    cited = distinct_cited_source_ids(store)
    checked = sum(
        1
        for source_id in cited
        if (path := paths.get(source_id)) is not None and Path(path).is_file()
    )
    return checked, len(cited) - checked


def warn_missing_cited_sources(store: Store, *, command: str) -> tuple[str, ...]:
    missing = missing_cited_source_files(store)
    if missing:
        print(
            f"{command}: warning: missing cited source file(s) ({len(missing)}): "
            f"{json.dumps(list(missing))}",
            file=sys.stderr,
        )
    return missing


def refuse_strict_missing_cited_sources(store: Store, *, strict: bool) -> None:
    if strict and missing_cited_source_files(store):
        raise ValueError(STRICT_MISSING_CITED_MESSAGE)


def mapped_document_input_paths(paths: dict[str, str]) -> tuple[Path, ...]:
    return tuple(Path(path) for path in paths.values())
