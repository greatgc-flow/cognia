"""Publish a pinned invented Hermes export."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import NoReturn


class _InvalidSyntax(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _InvalidSyntax


def make_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="python -m cognia.cli.hermes_link_export",
        description="Publish from the registered layout under ~/.cognia/hermes-export.",
        epilog="Use checkout/notes for sources, controls for the list, rules, approvals, store and inventory, "
               "independent/marker.json for the marker, and publication/serving for the export.",
        allow_abbrev=False,
    )
    for role in ("checkout", "source-root", "source-list", "forms", "grade-rules", "locator-rules", "store",
                 "marker", "publication-root", "publication", "inventory"):
        parser.add_argument(f"--{role}", required=True, type=Path)
    parser.add_argument("--rule-revision", type=int, required=True)
    parser.add_argument("--export-number", type=int, required=True)
    parser.add_argument("--approval", dest="approvals", action="append", type=Path, default=[])
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--withdraw", metavar="ID")
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = make_parser().parse_args(argv)
    except _InvalidSyntax:
        print("INVALID_SYNTAX", file=sys.stderr)
        return 2

    from cognia.application.hermes_link_command import Request, run_export

    fields = vars(args)
    fields["approvals"] = tuple(fields["approvals"])
    outcome = run_export(Request(**fields))
    stream = sys.stderr if outcome.exit_code else sys.stdout
    print(outcome.code, file=stream)
    if outcome.retired:
        print("A session that observed withdrawal stays closed and must restart. "
              "Text already delivered cannot be recalled.", file=stream)
    if outcome.cleanup_failed:
        print("EXPORT_CLEANUP_FAILED", file=stream)
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
