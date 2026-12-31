"""Render a validated communication-synthesis store as an offline HTML hub."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from deliverable_render.cli._argparse import StoreOnce, configure_parser, parse_cli_args
from deliverable_render.cli._output import publish
from deliverable_render.cli._source_availability import (
    mapped_document_input_paths,
    refuse_strict_missing_cited_sources,
    warn_missing_cited_sources,
)
from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store import Document, Store
from deliverable_render.store.communication import adapt_store, load_profile

_RELATIVE_URL_TEMPLATE = "{path}#page={page}"
_ABSOLUTE_URL_TEMPLATE = "file://{path}#page={page}"


def _store_with_paths_relative_to_hub(store: Store, hub_dir: Path) -> Store:
    """Rewrite document paths to POSIX paths relative to the hub output folder."""
    resolved_hub_dir = hub_dir.resolve()
    relative_documents: list[Document] = []
    for document in store.documents:
        absolute_path = Path(document.path).resolve()
        try:
            relative = absolute_path.relative_to(resolved_hub_dir)
        except ValueError as exc:
            raise ValueError(
                "source " f"{document.stable_id!r} cannot be linked relative to the output folder"
            ) from exc
        # "./" keeps a colon in the first segment from being read as a URL scheme or drive.
        relative_documents.append(Document(document.stable_id, f"./{relative.as_posix()}"))
    return Store(
        records=store.records,
        documents=tuple(relative_documents),
        fund=store.fund,
        periods=store.periods,
        themes=store.themes,
        gaps=store.gaps,
    )


def main(argv: list[str] | None = None) -> int:
    parser = configure_parser(argparse.ArgumentParser(description="Render an offline evidence hub"))
    parser.add_argument("--store", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--document-paths", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--document-root", type=Path, default=None, action=StoreOnce)
    parser.add_argument("--out", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--title", default=None, action=StoreOnce)
    parser.add_argument("--view", choices=("list", "grid"), default="list", action=StoreOnce)
    parser.add_argument(
        "--link-mode",
        choices=("absolute", "relative"),
        default="absolute",
        action=StoreOnce,
    )
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Refuse publication when a cited evidence source file is missing locally",
    )
    parsed = parse_cli_args(parser, argv)
    if isinstance(parsed, int):
        return parsed
    args = parsed
    if args.link_mode == "relative" and args.document_root is None:
        print("render-html-hub: --link-mode relative requires --document-root", file=sys.stderr)
        return 2
    try:
        data, paths = load_profile(
            args.store, args.document_paths, document_root=args.document_root
        )
        store = adapt_store(data, paths, document_root=args.document_root)
        # Availability checks below need the filesystem paths, so only the links are rewritten.
        link_store = store
        if args.link_mode == "relative":
            # publish() replaces a symlinked --out in place, so resolve its folder, not its target.
            link_store = _store_with_paths_relative_to_hub(store, args.out.parent.resolve())
            url_template = _RELATIVE_URL_TEMPLATE
        else:
            url_template = _ABSOLUTE_URL_TEMPLATE
        title = (
            args.title
            if args.title is not None
            else (store.fund.name if store.fund is not None else "Evidence hub")
        )
        html = render_html(
            link_store,
            RenderSpec(title=title, document_url_template=url_template, view=args.view),
        )
        warn_missing_cited_sources(store, command="render-html-hub")
        refuse_strict_missing_cited_sources(store, strict=args.strict)
        publish(
            args.out,
            html.encode("utf-8"),
            (args.store, args.document_paths, *mapped_document_input_paths(paths)),
            force=args.force,
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"render-html-hub: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
