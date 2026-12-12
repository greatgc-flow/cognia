"""`cognia` command line. Thin: every command calls LabService use cases only."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from cognia.application.lab_service import LabService
from cognia.application.redact import redact, redact_info, redact_json
from cognia.contracts.lab import LabError
from cognia.web.server import serve


def build_service(data_root: Path) -> LabService:
    """TODO(lead): wire real adapters (HF catalog, artifact registry, SQLite job store, engines, host probe)
    after the lane merges. Until then only `--fake` works."""
    raise NotImplementedError("real adapters are not wired yet; use --fake")


def _service(args) -> LabService:
    root = Path(args.data_root)
    if args.fake:
        from cognia.testing.fakes import build_fake_service
        return build_fake_service(root)
    return build_service(root)


def _print(text: str) -> None:
    print(redact(text))


def _print_json(model) -> None:
    print(json.dumps(redact_json(model.model_dump(mode="json")), ensure_ascii=False, indent=2))


def _cmd_doctor(svc: LabService, args) -> int:
    d = svc.doctor()
    if args.json:
        _print_json(d)
        return 0
    _print("Cognia is ready." if d.ready else "Cognia needs attention.")
    for c in d.checks:
        _print(f"  [{'ok' if c.ok else '!!'}] {c.id}: {c.message}")
        if c.action:
            _print(f"       -> {c.action}")
    return 0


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
    serve(svc, port=args.port, open_browser=not args.no_browser)
    return 0


def make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="cognia")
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
    w = add("web", _cmd_web, help="start the local WebUI (127.0.0.1 only)")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--no-browser", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = make_parser().parse_args(argv)
    try:
        try:
            svc = _service(args)
        except NotImplementedError:
            print("error: real adapters are not wired yet; pass --fake to use the deterministic fakes.", file=sys.stderr)
            return 2
        return args.fn(svc, args)
    except LabError as e:
        i = redact_info(e.info)
        print(f"error {i.code}: {i.message}" + (f"\n  -> {i.action}" if i.action else ""), file=sys.stderr)
        return 1
    except Exception:
        print("error INTERNAL: Unexpected internal error.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
