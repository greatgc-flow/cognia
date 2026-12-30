"""Cognia command line for the local application use cases."""
from __future__ import annotations

import argparse
import json
import os
import sys
from importlib import import_module
from pathlib import Path
from typing import TYPE_CHECKING

from cognia.application.redact import redact, redact_info, redact_json
from cognia.contracts.lab import JobState, LabError
from cognia.contracts.ports import NotFound

if TYPE_CHECKING:
    from cognia.application.lab_compare import LabCompare, open_lab_compare
    from cognia.application.lab_service import LabService
    from cognia.application.wiring import build_service
    from cognia.web.server import serve


_LEGACY_DISPATCH = {
    "open_lab_compare": "cognia.application.lab_compare",
    "build_service": "cognia.application.wiring",
    "serve": "cognia.web.server",
}


def __getattr__(name: str):
    # Preserve existing access to the dispatch functions without importing their
    # adapters when the console starts on the evidence path.
    if name not in _LEGACY_DISPATCH:
        raise AttributeError(name)
    return getattr(import_module(_LEGACY_DISPATCH[name]), name)


def _service(args) -> LabService:
    root = Path(args.data_root)
    if args.fake:
        from cognia.testing.fakes import build_fake_service
        return build_fake_service(root)
    if getattr(args, "install_runtime", False):
        return build_service(root, install_llama=True, runtime_archives=args.runtime_archives)
    return build_service(root)


def _print(text: str) -> None:
    print(redact(text))


def _print_json(model) -> None:
    print(json.dumps(redact_json(model.model_dump(mode="json")), ensure_ascii=False, indent=2))


def _cmd_doctor(svc: LabService, args) -> int:
    d = svc.doctor()
    if args.json:
        _print_json(d)
        return 0 if d.ready else 1
    _print("Cognia is ready." if d.ready else "Cognia needs attention.")
    for c in d.checks:
        _print(f"  [{'ok' if c.ok else '!!'}] {c.id}: {c.message}")
        if c.action:
            _print(f"       -> {c.action}")
    return 0 if d.ready else 1


def _cmd_inspect(svc: LabService, args) -> int:
    r = svc.inspect(args.ref)
    if args.json:
        _print_json(r)
        return 0
    _print(f"{r.repo.repo_id} @ {r.repo.commit[:12]}  license={r.card.get('license', 'unknown')}  {r.compatibility.status}")
    for v in r.variants:
        mark = " (recommended)" if v.recommended else ""
        _print(f"  {v.variant_id}: {v.total_bytes} bytes, {v.compatibility.status}{mark}")
        for reason in v.compatibility.reasons:
            _print(f"      {reason}")
    return 0


def _cmd_jobs(svc: LabService, args) -> int:
    jobs = svc.jobs()
    if not jobs:
        print("No jobs.")
    for j in jobs:
        prog = "" if j.progress_bytes is None else f" {j.progress_bytes}/{j.total_bytes if j.total_bytes is not None else '?'} bytes"
        _print(f"{j.job_id}  {j.kind.value}  {j.state.value}  {j.stage}{prog}")
    return 0


def _cmd_web(svc: LabService, args) -> int:
    if args.fake:
        serve(svc, port=args.port, open_browser=not args.no_browser)
    else:
        from cognia.application.evidence import open_evidence
        from cognia.application.facade import classified_storage_text
        from cognia.application.private_folders import FolderNotPrivate
        from cognia.application.wiring import storage_error

        root = Path(args.data_root)
        jobs = getattr(svc, "store", None)
        try:
            evidence = open_evidence(root, preserve_storage_faults=True, check_local_folders=True)
        except FolderNotPrivate as exc:
            if jobs is not None:
                jobs.close()
            print(f"error STORAGE_UNAVAILABLE: {exc.advice}", file=sys.stderr)
            return 1
        except OSError as exc:
            if classified_storage_text(exc) is None:
                raise
            if jobs is not None:
                jobs.close()
            raise storage_error(exc) from None
        host = getattr(svc, "host", None)
        lab = open_lab_compare(root, jobs=jobs, probe=host.probe if host is not None else None)
        extra = {} if evidence is None else {"knowledge": evidence, "identity": evidence.identity}
        serve(svc, port=args.port, open_browser=not args.no_browser, compare=lab.web_comparison(), **extra)
    return 0


def _cmd_compare(lab: LabCompare, args) -> int:
    if args.lab_command == "compare" and args.task is None and not args.fake:
        result = lab.offline_smoke(offline=args.offline, manifest=args.manifest, export_manifest=args.export_manifest)
        if args.json:
            print(json.dumps(redact_json(result), ensure_ascii=False, indent=2))
        else:
            coverage = result["coverage"]
            _print(f"{result['job_id']}  {result['state']}  {coverage['completed_arms']}/4 arms  "
                   f"{coverage['completed']}/{coverage['total']} cases")
            for arm in result["arms"]:
                if arm["error"]:
                    _print(f"{arm['arm_id']}  {arm['error']['code']}  {arm['error']['message']}")
        return int(result["partial"] or result["state"] != JobState.SUCCEEDED)
    receipt = lab.smoke(
        task=args.task or "retrieval", offline=args.offline, fake=args.fake,
        manifest=args.manifest, export_manifest=args.export_manifest,
    )
    if args.json:
        _print_json(receipt)
    else:
        _print(f"{receipt.job_id}  {receipt.state.value}")
    return 0 if receipt.state == JobState.SUCCEEDED else 1


def _cmd_report(lab: LabCompare, args) -> int:
    sys.stdout.write(lab.report(args.job_id, args.format))
    return 0


def _cmd_prune_preview(lab: LabCompare, args) -> int:
    in_use = None if args.in_use is None else frozenset(args.in_use)
    _print(json.dumps(lab.prune_preview(in_use=in_use)))
    return 0


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, include_product=False, **kwargs):
        super().__init__(*args, **kwargs)
        self._include_product = include_product

    def add_subparsers(self, **kwargs):
        commands = super().add_subparsers(**kwargs)
        if self._include_product:
            from cognia.cli import product

            product.register(commands)
        return commands

    def error(self, message):
        if self.get_default("product_command"):
            from cognia.cli import product

            raise product.InvalidRequest
        if self.get_default("hermes_command"):
            raise _HermesSyntax
        super().error(message)


class _HermesSyntax(Exception):
    pass


def _hermes_syntax() -> int:
    print("INVALID_SYNTAX", file=sys.stderr)
    return 2


def _run_hermes(args: argparse.Namespace) -> int:
    from cognia.application.hermes_link_command import Request, run_export

    fields = vars(args).copy()
    for unused in ("cmd", "data_root", "hermes_command"):
        fields.pop(unused)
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


def make_parser() -> argparse.ArgumentParser:
    p = _Parser(prog="cognia")
    p.add_argument("--data-root", default=os.environ.get("COGNIA_HOME", str(Path.home() / ".cognia")))
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, **kw):
        sp = sub.add_parser(name, **kw)
        sp.add_argument("--fake", action="store_true", help="use deterministic in-memory fakes")
        sp.set_defaults(fn=fn)
        return sp

    d = add("doctor", _cmd_doctor, help="check this machine")
    d.add_argument("--json", action="store_true")
    i = add("inspect", _cmd_inspect, help="inspect a Hugging Face model URL or id")
    i.add_argument("ref")
    i.add_argument("--json", action="store_true")
    add("jobs", _cmd_jobs, help="list jobs")
    w = add("serve", _cmd_web, aliases=["web"], help="start the local WebUI (127.0.0.1 only)")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--no-browser", action="store_true")
    w.add_argument("--install-runtime", action="store_true", help="install the pinned llama.cpp runtime before serving")
    w.add_argument("--runtime-archives", type=Path, help="read pinned ZIPs from this directory with --install-runtime")

    lab = sub.add_parser("lab", help="run local comparisons and view evidence")
    commands = lab.add_subparsers(dest="lab_command", required=True)
    for name, task in (("search", "retrieval"), ("extract", "extraction"), ("compare", "retrieval")):
        comparison = commands.add_parser(name)
        comparison.set_defaults(fn=_cmd_compare, task=task)
        if name == "compare":
            comparison.add_argument("--task", choices=("retrieval", "extraction"), default=None)
        comparison.add_argument("--suite", choices=("smoke",), default="smoke")
        comparison.add_argument("--offline", action="store_true")
        comparison.add_argument("--fake", action="store_true", help="use deterministic synthetic inputs")
        comparison.add_argument("--json", action="store_true")
        comparison.add_argument("--manifest", type=Path, help="replay a manifest inside the data root")
        comparison.add_argument("--export-manifest", type=Path, help="export to a new file inside the data root")

    report = commands.add_parser("report")
    report.add_argument("job_id")
    report.add_argument("--format", choices=("jsonl", "csv", "html"), default="jsonl")
    report.set_defaults(fn=_cmd_report)
    prune = commands.add_parser("prune", help="preview artifact removal candidates")
    prune.add_argument("--in-use", nargs="*", metavar="ARTIFACT_ID", help="complete active artifact list, if known")
    prune.set_defaults(fn=_cmd_prune_preview)
    from cognia.cli import evidence

    evidence.register(sub.add_parser("kb", help="work with knowledge-base evidence", include_product=True))
    hermes = sub.add_parser(
        "hermes-export",
        help="publish a pinned invented Hermes export",
        description="Publish from the registered layout under ~/.cognia/hermes-export.",
        epilog="Use checkout/notes for sources, controls for the list, rules, approvals, store and inventory, "
               "independent/marker.json for the marker, and publication/serving for the export.",
        allow_abbrev=False,
    )
    hermes.set_defaults(hermes_command=True)
    for role in ("checkout", "source-root", "source-list", "forms", "grade-rules", "locator-rules", "store",
                 "marker", "publication-root", "publication", "inventory"):
        hermes.add_argument(f"--{role}", required=True, type=Path)
    hermes.add_argument("--rule-revision", type=int, required=True)
    hermes.add_argument("--export-number", type=int, required=True)
    hermes.add_argument("--approval", dest="approvals", action="append", type=Path, default=[])
    hermes.add_argument("--evidence", type=Path)
    hermes.add_argument("--withdraw", metavar="ID")
    return p


def main(argv: list[str] | None = None) -> int:
    from cognia.cli import product

    parser = make_parser()
    try:
        args, remaining = parser.parse_known_args(argv)
    except product.InvalidRequest:
        return product.invalid_request()
    except _HermesSyntax:
        return _hermes_syntax()
    is_product = getattr(args, "product_command", False)
    if remaining:
        if is_product:
            return product.invalid_request()
        if args.cmd == "hermes-export":
            return _hermes_syntax()
        parser.error(f"unrecognized arguments: {' '.join(remaining)}")
    try:
        if args.cmd == "hermes-export":
            return _run_hermes(args)
        if args.cmd == "kb":
            if is_product:
                return product.run(args)
            from cognia.cli import evidence

            return evidence.run(args)
        for name in _LEGACY_DISPATCH:
            if name not in globals():
                globals()[name] = __getattr__(name)
        if args.cmd == "lab":
            return args.fn(open_lab_compare(Path(args.data_root)), args)
        try:
            svc = _service(args)
        except LabError as exc:
            if (args.fn is _cmd_web and not args.fake and exc.info.code == "STORAGE_UNAVAILABLE"
                    and exc.info.stage == "startup" and exc.info.message == "Private storage is unavailable."):
                from cognia.application.private_folders import FolderNotPrivate, problem

                root = Path(args.data_root).absolute()
                try:
                    refusal = problem(root, allow_missing=True)
                    if refusal is None:
                        try:
                            (root / "lab").lstat()
                        except FileNotFoundError:
                            pass
                        else:
                            refusal = problem(root / "lab")
                    advice = FolderNotPrivate(*refusal).advice if refusal is not None else None
                except (OSError, RuntimeError, ValueError):
                    advice = None
                if advice is not None:
                    print(f"error STORAGE_UNAVAILABLE: {advice}", file=sys.stderr)
                    return 1
            raise
        return args.fn(svc, args)
    except (LabError, NotFound) as e:
        if isinstance(e, NotFound):
            from cognia.application.wiring import storage_error

            e = storage_error(e)
        i = redact_info(e.info)
        print(f"error {i.code}: {i.message}" + (f"\n  -> {i.action}" if i.action else ""), file=sys.stderr)
        return 1
    except Exception as e:
        # Imported here only: policy_config pulls in the compiler, which a plain CLI start must not load.
        from cognia.application.policy_config import PolicyConfigError, service_config_path

        if not isinstance(e, PolicyConfigError):
            print("error INTERNAL: Unexpected internal error.", file=sys.stderr)
            return 1
        action = ("Fix the TOML syntax; in Windows paths use / or doubled \\\\." if e.code == "INVALID_CONFIG_SYNTAX"
                  else "Fix that entry; see service.example.toml next to the program.")
        print(f"error {e.code}: service.toml ({service_config_path()}): {str(e).removeprefix(e.code + ': ')}"
              f"\n  -> {action}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
