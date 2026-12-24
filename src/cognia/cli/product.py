
"""Translate product commands to authorized CKS requests and results."""

from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path
from uuid import uuid4

from cognia.application.next_command import labelled
from cognia.cli import evidence
from cognia.contracts import cks


_PATCH_LIMIT = 1_048_576
_RESTORE_COMMAND = r'cognia kb restore "<backup-folder>" "%USERPROFILE%\<new-folder>"'
_RESTORE_LABEL = (
    "To restore: <backup-folder> is the folder you gave to kb backup (it holds cognia-backup.json). "
    "<new-folder> is a new name, outside the backup and the knowledge base."
)


class InvalidRequest(ValueError):
    """A product command could not be translated to a CKS request."""


def register(commands) -> None:
    def add(group, name, operation=None, *, summary=None):
        if group is commands:
            parser = evidence.add_kb_verb(group, name, summary=summary, allow_abbrev=False)
        else:
            parser = group.add_parser(name, allow_abbrev=False)
        parser.set_defaults(product_command=True, operation=operation)
        return parser

    add(commands, "setup", "setup", summary="set up a private knowledge base").add_argument("folder", type=Path)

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

    backup = add(commands, "backup", "backup", summary="back up the selected knowledge base")
    backup.add_argument("destination", type=Path)
    restore = add(commands, "restore", "restore", summary="verify and restore a knowledge base")
    restore.add_argument("backup", type=Path)
    restore.add_argument("destination", type=Path)
    rebind = add(commands, "rebind", "rebind",
                 summary="select a restored or moved knowledge base (use --from for a direct rename)")
    rebind.add_argument("--from", dest="old_service", type=Path)

    for command in (compile_source, wiki_open, correct):
        command.add_argument("--revision", type=int, default=1)
    for mutation in (compile_source, approve, correct, audit):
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


def _knowledge_files(args: Namespace, request_id: str) -> dict:
    from cognia.application import kb_backup
    from cognia.application.private_folders import FolderNotPrivate

    root = Path(args.data_root)
    try:
        if args.operation == "backup":
            facade = open_product(root)
            if isinstance(facade, evidence._UnconfiguredFacade):
                return facade.init(request_id)
            data = kb_backup.backup(facade, root, args.destination, args.namespace, args.scope_ids)
        elif args.operation == "restore":
            data = kb_backup.restore(args.backup, args.destination)
        else:
            data = kb_backup.rebind(root, args.old_service, args.namespace, args.scope_ids)
    except kb_backup.Unconfigured:
        return evidence._unconfigured(request_id, root)
    except Exception as exc:
        if args.operation == "restore" and isinstance(exc, FolderNotPrivate):
            reason = exc.advice.partition(" In cmd run: ")[0]
            advice = labelled(
                _RESTORE_LABEL + " Use a new folder under a parent you own with private permissions. "
                "Replace the entire second quoted path below with that folder's full path.",
                _RESTORE_COMMAND,
            )
            return evidence._failure(request_id, "UNAVAILABLE", reason + "\n" + advice, retryable=True)
        error = kb_backup.failure(exc)
        if error is None:
            local = evidence._local_failure(request_id, exc)
            if local is not None:
                return local
            raise
        code, message, retryable = error
        if args.operation == "restore" and message in (kb_backup._LAYOUT, kb_backup._OCCUPIED):
            message += "\n" + labelled(_RESTORE_LABEL + " If both are right, check service.toml.", _RESTORE_COMMAND)
        return evidence._failure(request_id, code, message, retryable=retryable)
    return evidence._result(request_id, "OK", data, None)


def run(args: Namespace) -> int:
    request_id = uuid4().hex
    try:
        if args.operation == "setup":
            from cognia.application.kb_setup import SetupRefused, setup

            try:
                result = evidence._result(request_id, "OK", setup(args.folder), None)
            except SetupRefused as exc:
                message = str(exc)
                if message.endswith("Choose a new folder."):
                    message += "\n" + labelled(
                        "To keep your current knowledge base, do not run this; nothing was changed. "
                        "This makes a separate, NEW knowledge base (<new-folder> is a name that does not exist yet):",
                        r'cognia kb setup "%USERPROFILE%\<new-folder>"',
                    )
                result = evidence._failure(request_id, exc.code, message, retryable=exc.retryable)
            cks.validate("envelope.result", result)
        elif args.operation in {"backup", "restore", "rebind"}:
            result = _knowledge_files(args, request_id)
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

    try:
        print(line)
    except UnicodeEncodeError:
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    evidence.echo(result, show_next=args.operation in {"setup", "restore"})
    return 1 if result["status"] in ("FAILED", "CANCELLED") else 0
