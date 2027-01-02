"""CLI entry points for Word memo rendering."""

from __future__ import annotations

import argparse
import hashlib
import sys
import tempfile
from pathlib import Path

from deliverable_render.cli._argparse import StoreOnce, configure_parser, parse_cli_args
from deliverable_render.cli._output import publish
from deliverable_render.docx.memo import (
    StructuredStore,
    render_change_memo,
    render_continuity_memo,
)
from deliverable_render.store.communication import (
    CommunicationRenderError,
    adapt_memo,
    adapt_store,
    load_profile_bytes,
)


def build_parser() -> argparse.ArgumentParser:
    parser = configure_parser(
        argparse.ArgumentParser(description="Render consultant memos to Word documents")
    )
    parser.add_argument(
        "--store", required=True, type=Path, help="Structured store JSON path", action=StoreOnce
    )
    parser.add_argument(
        "--out", required=True, type=Path, help="Output .docx path", action=StoreOnce
    )
    parser.add_argument(
        "--profile",
        choices=("legacy", "communication-synthesis"),
        default="legacy",
        action=StoreOnce,
    )
    parser.add_argument(
        "--document-paths",
        type=Path,
        help="Explicit source ID to local path JSON",
        action=StoreOnce,
    )
    parser.add_argument(
        "--document-root",
        type=Path,
        default=None,
        help="Resolve relative paths in --document-paths against this folder",
        action=StoreOnce,
    )
    parser.add_argument(
        "--memo-overlay",
        type=Path,
        help="Reviewed memo rows and period IDs JSON",
        action=StoreOnce,
    )
    parser.add_argument("--force", action="store_true", help="Replace an existing output")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Reject unpinned or stale memo overlays before publishing",
    )
    parser.add_argument(
        "--kind",
        choices=("change", "continuity"),
        default="change",
        help="Memo type to render (default: change)",
        action=StoreOnce,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parsed = parse_cli_args(build_parser(), argv)
    if isinstance(parsed, int):
        return parsed
    args = parsed
    try:
        if args.profile == "legacy":
            if (
                args.document_paths is not None
                or args.memo_overlay is not None
                or args.document_root is not None
                or args.strict
            ):
                raise ValueError(
                    "--document-paths, --document-root, --memo-overlay, and --strict require "
                    "--profile communication-synthesis; the legacy profile does not use "
                    "document-path mappings, document roots, or memo overlays"
                )
            store = StructuredStore.from_json(args.store)
            with tempfile.TemporaryDirectory(prefix="render-docx-") as folder:
                staged = Path(folder) / "memo.docx"
                if args.kind == "change":
                    render_change_memo(store, staged)
                else:
                    render_continuity_memo(store, staged)
                publish(args.out, staged.read_bytes(), (args.store,), force=args.force)
            return 0
        if args.document_paths is None or args.memo_overlay is None:
            raise ValueError("communication-synthesis requires --document-paths and --memo-overlay")
        store_bytes = args.store.read_bytes()
        data, paths = load_profile_bytes(
            store_bytes, args.document_paths, document_root=args.document_root
        )
        store_sha256 = hashlib.sha256(store_bytes).hexdigest()
        # Require the same complete evidence mapping as the other outputs.
        render_store = adapt_store(data, paths, document_root=args.document_root)
        staleness_warnings: list[str] = []
        store = adapt_memo(
            data,
            args.memo_overlay,
            store_sha256=store_sha256,
            render_store=render_store,
            warnings=staleness_warnings,
        )
        if staleness_warnings:
            for warning in staleness_warnings:
                print(f"render-docx-memo: warning: {warning}", file=sys.stderr)
            if args.strict:
                raise CommunicationRenderError(
                    "strict mode rejects unpinned or stale memo overlays"
                )
        with tempfile.TemporaryDirectory(prefix="render-docx-") as folder:
            staged = Path(folder) / "memo.docx"
            if args.kind == "change":
                render_change_memo(store, staged)
            else:
                render_continuity_memo(store, staged)
            publish(
                args.out,
                staged.read_bytes(),
                (
                    args.store,
                    args.document_paths,
                    args.memo_overlay,
                    *(Path(document.path) for document in render_store.documents),
                ),
                force=args.force,
            )
    except CommunicationRenderError as exc:
        print(f"render-docx-memo: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError) as exc:
        print(f"render-docx-memo: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
