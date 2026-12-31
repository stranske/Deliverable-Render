"""Render computed return-statistic facts as an offline HTML page."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from deliverable_render.cli._output import publish
from deliverable_render.cli._source_availability import (
    cited_source_counts,
    refuse_strict_missing_cited_sources,
    warn_missing_cited_sources,
)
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
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Refuse publication when a cited evidence source file is missing locally",
    )
    args = parser.parse_args(argv)
    try:
        store = adapt_metric_facts(args.metrics, args.returns, args.document_root)
        checked, missing = cited_source_counts(store)
        print(
            f"render-metrics: {checked} source document(s) checked, {missing} missing",
            file=sys.stderr,
        )
        warn_missing_cited_sources(store, command="render-metrics")
        html = render_html(
            store,
            RenderSpec(
                title=args.title,
                document_url_template="file://{path}#page={page}",
            ),
        )
        refuse_strict_missing_cited_sources(store, strict=args.strict)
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
