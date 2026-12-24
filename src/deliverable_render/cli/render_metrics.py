"""Render computed return-statistic facts as an offline HTML page."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from deliverable_render.cli._output import publish
from deliverable_render.html import RenderSpec, render_html
from deliverable_render.store.metric_facts import adapt_metric_facts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render return-statistic metric facts as an offline HTML page"
    )
    parser.add_argument("--metrics", required=True, type=Path)
    parser.add_argument("--returns", required=True, type=Path)
    parser.add_argument("--document-root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--title", default="Return statistics")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        store = adapt_metric_facts(args.metrics, args.returns, args.document_root)
        source_paths = tuple(Path(document.path) for document in store.documents)
        checked = sum(1 for path in source_paths if path.is_file())
        missing = len(source_paths) - checked
        print(
            f"render-metrics: {checked} source document(s) checked, {missing} missing",
            file=sys.stderr,
        )
        html = render_html(
            store,
            RenderSpec(
                title=args.title,
                document_url_template="file://{path}#page={page}",
            ),
        )
        source_documents = tuple(Path(document.path) for document in store.documents)
        publish(
            args.out,
            html.encode("utf-8"),
            (args.metrics, args.returns, *source_documents),
            force=args.force,
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"render-metrics: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
