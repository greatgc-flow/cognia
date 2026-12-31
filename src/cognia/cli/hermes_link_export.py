"""Publish a pinned invented Hermes export."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import NoReturn


_PUBLICATION_GUIDANCE = (
    "Give exactly one of --export-number, --withdraw and --repair. A newer export replaces the published folder. "
    "--withdraw ID, repeatable, takes the entry out of service and records it in the store, without a build "
    "or source access. "
    "A run sets aside a published folder that may serve a withdrawn entry, even when it refuses; a folder "
    "that serves no entry known to be withdrawn stays during a refusal. A withdrawal made directly in the "
    "store is known only from the next run. --repair E:R:D, with the values of the line "
    "'marker E:R store D', adopts the store history after a restore, a cut write or a lost journal."
)
_SYNTAX_GUIDANCE = "Use exactly one of --export-number N, --withdraw ID (repeatable), or --repair E:R:D. See --help."


class _InvalidSyntax(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _InvalidSyntax


def _confirmation(value: str) -> tuple[int, int, str]:
    match = re.fullmatch(r"([0-9]{1,18}):([0-9]{1,18}):([0-9a-f]{64})", value)
    if match is None:
        raise argparse.ArgumentTypeError("E:R:D")
    return int(match[1]), int(match[2]), match[3]


def make_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="python -m cognia.cli.hermes_link_export",
        description="Publish from the registered layout under ~/.cognia/hermes-export.",
        epilog="Use checkout/notes for sources, controls for the list, rules, approvals, store and inventory, "
               "independent/marker.json for the marker, and publication/serving for the export. "
               "Each --approval file is controls/approval.json or lies directly in controls/approvals. "
               "Keep the journal that the run writes beside the export. "
               + _PUBLICATION_GUIDANCE,
        allow_abbrev=False,
    )
    for role in ("checkout", "source-root", "source-list", "forms", "grade-rules", "locator-rules", "store",
                 "marker", "publication-root", "publication", "inventory"):
        parser.add_argument(f"--{role}", required=True, type=Path)
    parser.add_argument("--rule-revision", type=int, required=True)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument("--export-number", type=int)
    command.add_argument("--withdraw", action="append", metavar="ID", default=[])
    command.add_argument("--repair", type=_confirmation, metavar="E:R:D")
    parser.add_argument("--approval", dest="approvals", action="append", type=Path, default=[])
    parser.add_argument("--evidence", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    try:
        args = make_parser().parse_args(argv)
    except _InvalidSyntax:
        from cognia.application.hermes_link_command import Outcome

        outcome = Outcome("INVALID_SYNTAX", 2, notes=(_SYNTAX_GUIDANCE,))
    else:
        from cognia.application.hermes_link_command import Request, run_export

        fields = vars(args)
        fields["approvals"] = tuple(fields["approvals"])
        fields["withdraw"] = tuple(fields["withdraw"])
        outcome = run_export(Request(**fields))
    stream = sys.stderr if outcome.exit_code else sys.stdout
    print(outcome.code, file=stream)
    for note in outcome.notes:
        print(note, file=stream)
    if outcome.cleanup_failed:
        print("EXPORT_CLEANUP_FAILED", file=stream)
    return outcome.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
