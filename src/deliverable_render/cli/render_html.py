"""Render a validated communication-synthesis store as an offline HTML hub."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from deliverable_render.cli._argparse import StoreOnce, configure_parser, parse_cli_args
from deliverable_render.cli._output import publish
from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store.communication import adapt_profile


def main(argv: list[str] | None = None) -> int:
    parser = configure_parser(argparse.ArgumentParser(description="Render an offline evidence hub"))
    parser.add_argument("--store", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--document-paths", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--document-root", type=Path, default=None, action=StoreOnce)
    parser.add_argument("--out", required=True, type=Path, action=StoreOnce)
    parser.add_argument("--title", default=None, action=StoreOnce)
    parser.add_argument("--view", choices=("list", "grid"), default="list", action=StoreOnce)
    parser.add_argument("--force", action="store_true")
    parsed = parse_cli_args(parser, argv)
    if isinstance(parsed, int):
        return parsed
    args = parsed
    try:
        store = adapt_profile(args.store, args.document_paths, document_root=args.document_root)
        title = (
            args.title
            if args.title is not None
            else (store.fund.name if store.fund is not None else "Evidence hub")
        )
        html = render_html(
            store,
            RenderSpec(
                title=title, document_url_template="file://{path}#page={page}", view=args.view
            ),
        )
        source_documents = tuple(Path(document.path) for document in store.documents)
        publish(
            args.out,
            html.encode("utf-8"),
            (args.store, args.document_paths, *source_documents),
            force=args.force,
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"render-html-hub: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
