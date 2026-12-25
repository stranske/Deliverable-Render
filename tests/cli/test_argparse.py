"""Tests for shared rendering CLI argparse helpers."""

from __future__ import annotations

import argparse
from pathlib import Path

from deliverable_render.cli._argparse import StoreOnce, configure_parser, parse_cli_args
from deliverable_render.cli.render_docx import build_parser as build_docx_parser


def test_store_once_accepts_first_value() -> None:
    parser = configure_parser(argparse.ArgumentParser())
    parser.add_argument("--out", type=Path, action=StoreOnce)
    args = parser.parse_args(["--out", "hub.html"])
    assert args.out == Path("hub.html")


def test_store_once_rejects_duplicate_option() -> None:
    parser = configure_parser(argparse.ArgumentParser())
    parser.add_argument("--store", type=Path, action=StoreOnce)
    result = parse_cli_args(parser, ["--store", "a.json", "--store", "b.json"])
    assert result == 2


def test_parse_cli_args_prints_duplicate_message_to_stderr(capsys) -> None:
    parser = configure_parser(argparse.ArgumentParser(prog="render-html-hub"))
    parser.add_argument("--store", type=Path, action=StoreOnce)
    result = parse_cli_args(parser, ["--store", "a.json", "--store", "b.json"])
    assert result == 2
    err = capsys.readouterr().err
    assert "--store" in err
    assert "cannot be specified more than once" in err


def test_deliberate_break_argparse_store_silently_overwrites_duplicate_flags() -> None:
    """Deliberate-break baseline: default store action keeps only the last --store value."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path)
    args = parser.parse_args(["--store", "first.json", "--store", "second.json"])
    assert args.store == Path("second.json")


def test_configure_parser_disables_exit_on_error() -> None:
    parser = configure_parser(argparse.ArgumentParser())
    assert parser.exit_on_error is False


def test_docx_parser_rejects_duplicate_profile() -> None:
    parser = build_docx_parser()
    result = parse_cli_args(
        parser,
        [
            "--store",
            "store.json",
            "--out",
            "memo.docx",
            "--profile",
            "legacy",
            "--profile",
            "communication-synthesis",
        ],
    )
    assert result == 2


def test_parse_cli_args_rejects_before_namespace_populated() -> None:
    parser = configure_parser(argparse.ArgumentParser())
    parser.add_argument("--store", type=Path, action=StoreOnce)
    parser.add_argument("--out", type=Path, action=StoreOnce)
    # Duplicate on first flag: second store value must not replace the first.
    namespace = argparse.Namespace()
    action_store = next(a for a in parser._actions if getattr(a, "dest", None) == "store")
    assert isinstance(action_store, StoreOnce)
    action_store(parser, namespace, Path("first.json"), "--store")
    try:
        action_store(parser, namespace, Path("second.json"), "--store")
        raised = False
    except argparse.ArgumentError:
        raised = True
    assert raised
    assert namespace.store == Path("first.json")
