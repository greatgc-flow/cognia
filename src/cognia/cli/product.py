
"""Translate product commands to authorized CKS requests and results."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from uuid import uuid4

from cognia.cli import evidence
from cognia.contracts import cks


_PATCH_LIMIT = 1_048_576


class InvalidRequest(ValueError):
    """A product command could not be translated to a CKS request."""


def register(commands) -> None:
    def add(group, name, operation=None, **kwargs):
        parser = group.add_parser(name, allow_abbrev=False, **kwargs)
        parser.set_defaults(product_command=True, operation=operation)
        return parser

    add(commands, "setup", "setup", help="set up a private knowledge base").add_argument("folder", type=Path)

    compile_source = add(commands, "compile", "compile")
    compile_source.add_argument("ref_id", metavar="source")
    compile_source.add_argument("--profile-id", required=True)

    proposal = add(commands, "proposal").add_subparsers(required=True)
    add(proposal, "read", "proposal_read").add_argument("proposal_id")

    approve = add(commands, "approve", "approve")
    approve.add_argument("proposal_id")
    approve.add_argument("--digest", required=True)
    approve.add_argument("--expiry", required=True)

    wiki = add(commands, "wiki").add_subparsers(required=True)
    wiki_open = add(wiki, "open", "read")
    wiki_open.add_argument("ref_id", metavar="item")

    correct = add(commands, "correct", "correct")
    correct.add_argument("ref_id", metavar="item")
    correct.add_argument("--kind", choices=("atom", "knowledge", "wiki"), default="knowledge")
    correct.add_argument("--from", choices=("-",), required=True, help="read the JSON correction from stdin")

    audit = add(commands, "audit", "audit")
    audit.add_argument("--scope", action="append", dest="audit_scopes")

    backup = add(commands, "backup", "backup")
    restore = add(commands, "restore", "restore")
    relocate = add(commands, "relocate", "relocate")
    for command in (backup, restore, relocate):
        command.add_argument("--destination-id", required=True)
    restore.add_argument("ref_id", metavar="backup")
    restore.add_argument("--verify-only", action="store_true", required=True)

    for command in (compile_source, wiki_open, correct, restore):
        command.add_argument("--revision", type=int, default=1)
    for mutation in (compile_source, approve, correct, audit, backup, restore, relocate):
        mutation.add_argument("--idempotency-key", required=True)


def _ref(args: Namespace, kind: str) -> dict:
    return {"namespace": args.namespace, "kind": kind, "id": args.ref_id, "revision": args.revision}


def _correction(args: Namespace) -> dict:
    stdin = getattr(sys.stdin, "buffer", sys.stdin)
    try:
        # UTF-8 uses up to four bytes per character. Keep the character limit below.
        raw = stdin.read(4 * _PATCH_LIMIT + 1)
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        else:
            raw.encode("utf-8")  # Strict encoding rejects surrogates in text streams.
    except UnicodeError as exc:
        raise InvalidRequest from exc
    if len(raw) > _PATCH_LIMIT:
        raise InvalidRequest
    try:
        patch = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise InvalidRequest from exc
    if not isinstance(patch, dict) or "target_ref" in patch:
        raise InvalidRequest
    return {**patch, "target_ref": _ref(args, args.kind)}


def _payload(args: Namespace) -> dict:
    match args.operation:
        case "compile":
            return {"source_version_refs": [_ref(args, "source_version")], "profile_id": args.profile_id}
        case "proposal_read":
            return {"proposal_id": args.proposal_id}
        case "approve":
            return {
                "proposal_id": args.proposal_id, "digest": args.digest,
                "decision": "APPROVE", "expiry": args.expiry,
            }
        case "read":
            return {"ref": _ref(args, "wiki")}
        case "correct":
            return _correction(args)
        case "audit":
            return {"mode": "structural", "full": False}
        case "backup" | "relocate":
            return {"destination_id": args.destination_id}
        case "restore":
            return {
                "destination_id": args.destination_id,
                "backup_ref": _ref(args, "backup"),
                "verify_only": True,
            }
        case _:
            raise InvalidRequest


def open_product(root: Path):
    """Open the local facade seam with authority supplied by composition."""
    return evidence.open_evidence(root)


def _dispatch(args: Namespace, request_id: str) -> dict:
    operation = args.operation
    contracts = cks.default()
    request = evidence._request(args, request_id, _payload(args))
    if operation == "audit" and args.audit_scopes:
        request["scope_ids"] = args.audit_scopes
    if contracts.index["operations"][operation]["mutation"]:
        request["idempotency_key"] = args.idempotency_key
    try:
        contracts.validate_request(operation, request)
    except cks.ContractViolation as exc:
        raise InvalidRequest from exc
    result = open_product(Path(args.data_root)).dispatch(operation, request)
    contracts.validate_result(operation, result)
    return result


def _invalid(request_id: str) -> dict:
    return evidence._failure(request_id, "INVALID_REQUEST", "Invalid product request.")


def invalid_request() -> int:
    print(json.dumps(_invalid(uuid4().hex)))
    return 1


def run(args: Namespace) -> int:
    request_id = uuid4().hex
    try:
        if args.operation == "setup":
            from cognia.application.kb_setup import SetupRefused, setup

            try:
                result = evidence._result(request_id, "OK", setup(args.folder), None)
            except SetupRefused as exc:
                result = evidence._failure(request_id, exc.code, str(exc), retryable=exc.retryable)
            cks.validate("envelope.result", result)
        else:
            result = _dispatch(args, request_id)
        line = json.dumps(result, allow_nan=False)
    except InvalidRequest:
        result = _invalid(request_id)
        line = json.dumps(result)
    except Exception as exc:
        result = evidence._local_failure(request_id, exc)
        if result is None:
            result = evidence._failure(request_id, "PERMANENT_FAILURE", "Product dispatch failed.")
        line = json.dumps(result)

    print(line)
    return 1 if result["status"] in ("FAILED", "CANCELLED") else 0
