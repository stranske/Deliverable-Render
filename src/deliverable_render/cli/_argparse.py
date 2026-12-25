"""Shared argparse helpers for rendering commands."""

from __future__ import annotations

import argparse
import sys


class StoreOnce(argparse.Action):
    """Reject a repeated option instead of silently overwriting the prior value."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        seen_attr = f"_store_once_{self.dest}"
        if getattr(namespace, seen_attr, False):
            raise argparse.ArgumentError(
                self, f"{option_string} cannot be specified more than once"
            )
        setattr(namespace, seen_attr, True)
        setattr(namespace, self.dest, values)


def configure_parser(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.exit_on_error = False
    return parser


def parse_cli_args(
    parser: argparse.ArgumentParser, argv: list[str] | None
) -> argparse.Namespace | int:
    try:
        return parser.parse_args(argv)
    except argparse.ArgumentError as exc:
        parser.print_usage(file=sys.stderr)
        print(f"{parser.prog}: error: {exc}\n", file=sys.stderr)
        return 2
