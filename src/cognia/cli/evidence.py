"""Translate knowledge-base console arguments to frozen CKS envelopes."""
from __future__ import annotations

import json
import sqlite3
import sys
from argparse import ArgumentParser, Namespace
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from cognia.application import next_command, refusal, schema_refusal
from cognia.application.redact import redact
from cognia.contracts import cks
from cognia.contracts.ports import NotFound

if TYPE_CHECKING:
    from cognia.application.evidence import LocalEvidence

_INTERACTIVE_CAPTURE_MS = 120_000
_PC_BUSY = "The PC is busy. Run the same command again."


def add_kb_verb(group, name, *, summary=None, **kwargs) -> ArgumentParser:
    if summary is None:
        return group.add_parser(name, **kwargs)
    parser = group.add_parser(name, help=summary, **kwargs)
    parser.set_defaults(_kb_public=True)
    return parser


def register(parser: ArgumentParser) -> None:
    parser.add_argument("--namespace", default="local")
    parser.add_argument("--scope-id", action="append", dest="scope_ids")
    commands = parser.add_subparsers(required=True)

    add_kb_verb(commands, "init").set_defaults(operation="init")
    add_kb_verb(commands, "doctor", summary="check the selected knowledge base").set_defaults(operation="doctor")
    add_kb_verb(commands, "reindex", summary="re-capture sources indexed before Korean matching").set_defaults(
        operation="reindex")
    embed = add_kb_verb(commands, "embed",
                        summary="prepare search by meaning (requires optional configuration and a pinned model)")
    embed.set_defaults(operation="embed")

    ingest = add_kb_verb(commands, "ingest",
                         summary="add a folder with --root-id, or one file with both single-file options")
    ingest.set_defaults(operation="capture")
    ingest.add_argument("--root-id", required=True,
                        help="Import root id from service.toml [[evidence]] (for example documents).")
    ingest.add_argument("--relative-path",
                        help="File path inside that import root; / or \\ both work.")
    ingest.add_argument("--idempotency-key",
                        help="Any new text for each new add; reuse only to repeat the same add.")

    remove = add_kb_verb(commands, "remove", summary="drop one added file from search; the captured copy stays")
    remove.set_defaults(operation="remove")
    remove.add_argument("--root-id", required=True,
                        help="Import root id the file was added from.")
    remove.add_argument("--relative-path", required=True,
                        help="Path the file was added with; the file may already be gone.")

    job = add_kb_verb(commands, "job", summary="check a capture job with job status JOB_ID")
    status = job.add_subparsers(required=True).add_parser("status")
    status.set_defaults(operation="status")
    status.add_argument("job_id")

    search = add_kb_verb(commands, "search",
                         summary="search by words (default), exact unit ID or meaning (optional model configuration)")
    search.set_defaults(operation="search")
    search.add_argument("query")
    search.add_argument("--mode", choices=("exact", "fts", "meaning"), default="fts")
    search.add_argument("--strict", action="store_true")
    search.add_argument("--top-k", type=int, choices=range(1, 101), metavar="N", default=20)

    trace = add_kb_verb(commands, "trace",
                        summary="trace a captured source or span with --kind source_version or --kind span")
    trace.set_defaults(operation="trace")
    trace.add_argument("ref_id")
    trace.add_argument("--kind", required=True, choices=(
        "source_version", "span", "chunk", "atom", "knowledge", "wiki", "index_unit",
    ))
    trace.add_argument("--revision", type=int, default=1)

    read = add_kb_verb(commands, "read", summary="read a captured span")
    read.set_defaults(operation="read")
    read.add_argument("ref_id")
    read.add_argument("--kind", choices=("span",), default="span")
    read.add_argument("--revision", type=int, default=1)

    context = add_kb_verb(commands, "context", summary="collect passages for a word query")
    context.set_defaults(operation="context")
    context.add_argument("query")
    context.add_argument("--max-tokens", type=int, default=2000)
    context.add_argument("--strict", action="store_true")

    add_kb_verb(commands, "capabilities", summary="show the selected knowledge base's capabilities").set_defaults(
        operation="capabilities")
    add_kb_verb(commands, "mcp", summary="serve the read-only evidence tools over stdio").set_defaults(operation="mcp")
    add_kb_verb(commands, "help", summary="show the available knowledge-base commands").set_defaults(
        operation="help", kb_help_parser=parser)

    public_names = [name for name, child in commands.choices.items() if child.get_default("_kb_public") is True]
    commands.metavar = "{" + ",".join(public_names) + "}"


def _payload(args: Namespace) -> dict:
    if args.operation == "capture":
        return {"root_id": args.root_id, "relative_path": args.relative_path}
    if args.operation == "status":
        return {"job_id": args.job_id}
    if args.operation == "search":
        mode = {"exact": "exact", "fts": "lexical", "meaning": "hybrid"}[args.mode]
        return {
            "query": args.query, "mode": mode,
            "strict": args.strict, "views": ["evidence"], "top_k": args.top_k,
        }
    if args.operation == "trace":
        return {
            "ref": {
                "namespace": args.namespace, "kind": args.kind,
                "id": args.ref_id, "revision": args.revision,
            },
            "direction": "ancestors",
            "edge_types": ["parsed_from", "chunk_of", "extracted_from", "represents",
                           "derived_from", "renders", "indexes"],
            "max_depth": 3,
            "max_nodes": 200,
        }
    if args.operation == "read":
        return {"ref": {
            "namespace": args.namespace, "kind": args.kind,
            "id": args.ref_id, "revision": args.revision,
        }}
    if args.operation == "context":
        return {
            "query": args.query, "max_tokens": args.max_tokens,
            "views": ["evidence"], "strict": args.strict,
        }
    return {}


def _deadline(milliseconds: int = 30_000, ceiling: int = 30_000) -> str:
    deadline = datetime.now(UTC) + timedelta(milliseconds=min(ceiling, milliseconds))
    return deadline.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _request(args: Namespace, request_id: str, payload: dict, *, interactive_capture: bool = False) -> dict:
    """Build the frozen request envelope around `payload`; the namespace selector stays verbatim."""
    max_tokens = args.max_tokens if args.operation == "context" else 2000
    request = {
        "version": cks.REQUEST_VERSION, "request_id": request_id, "trace_id": uuid4().hex,
        "namespace": args.namespace, "scope_ids": args.scope_ids or ["local"],
        "snapshot": "latest",
        "deadline_at": (_deadline(_INTERACTIVE_CAPTURE_MS, _INTERACTIVE_CAPTURE_MS)
                        if interactive_capture else _deadline()),
        "budget": {"max_items": 200, "max_bytes": 1048576, "max_tokens": max_tokens, "max_fanout": 8},
        "payload": payload,
    }
    if args.operation == "capture":
        request["idempotency_key"] = args.idempotency_key
    return request


def _result(request_id: str, status: str, data: dict | None, error: dict | None) -> dict:
    return {
        "version": "1.1", "request_id": request_id, "status": status,
        "snapshot": None, "data": data, "warnings": [],
        "usage": {"wall_ms": 0, "tokens_measured": None}, "error": error,
    }


def _failure(request_id: str, code: str, message: str, *, retryable: bool = False) -> dict:
    return _result(request_id, "FAILED", None, {
        "code": code, "retryable": retryable, "safe_message": message,
    })


UNCONFIGURED = ("Knowledge base not set up for data root {root}. Create {config} (copy service.example.toml; "
                "keep the name service.toml), uncomment [[evidence]], make service_root equal this data root "
                "or pass --data-root, or set COGNIA_SERVICE_CONFIG to use another file.{problem} "
                "Waiting or retrying will not help until this is set up.")


def _tail(text: str, limit: int = 700) -> str:
    return text if len(text) <= limit else "..." + text[-(limit - 3):]


def _config_text() -> str:
    from cognia.application.policy_config import service_config_path

    path = service_config_path()
    return "a service.toml (no location: set COGNIA_SERVICE_CONFIG)" if path is None else str(path)


def _home_advice(folders: Sequence[Path], budget: int) -> str:
    commands = [line for folder in folders if (line := next_command.set_home(folder)) is not None]
    if commands:
        all_commands = "\n".join(commands)
        if len(commands) == len(folders) and len(all_commands) <= budget:
            return all_commands
        more = "More folders are in the config file."
        budget -= len(more)
        included = []
        for line in commands:
            cost = len(line) + 1
            if cost <= budget:
                included.append(line)
                budget -= cost
        if included:
            return "\n".join((*included, more))
    return (
        "In the config file below, find the service_root for your knowledge base and set COGNIA_HOME to that "
        "full path in this cmd window. If you moved or restored it, choose the matching case below."
    )


def _setup_cases(root: Path, config: str, folders: Sequence[Path]) -> str:
    prefix = (
        f"Knowledge base not set up for data root {_tail(redact(str(root)), 400)}. "
        "Waiting or retrying will not help until this is set up.\n"
        + next_command.labelled(
            "First time on this account (makes a NEW, empty knowledge base):",
            r'cognia kb setup "%USERPROFILE%\CogniaKB"',
        )
        + "\nAlready set up, new cmd window (then run your command again, without --data-root):\n"
    )
    suffix = "\n" + "\n".join((
        next_command.labelled(
            "Moved or renamed the whole folder (the data root above is its new service folder; "
            "<previous-service> is the old service_root in the config file):",
            'cognia kb rebind --from "<previous-service>"',
        ),
        next_command.labelled(
            "Restored from a backup (the data root above is the restored service folder):",
            "cognia kb rebind",
        ),
        "If you use --data-root, add it after cognia. If you use a namespace, add --namespace and its name after kb.",
        f"Config file: {_tail(redact(config), 400)}",
    ))
    return prefix + _home_advice(folders, 2048 - len(prefix) - len(suffix)) + suffix


def _unconfigured(
    request_id: str, root: Path, problem: str | None = None, folders: Sequence[Path] | None = None,
) -> dict:
    from cognia.application import evidence_config

    if folders is None:
        problem, folders = evidence_config.lookup(root)
    config = _config_text()
    if problem is None or problem == evidence_config.NO_ENTRY:
        message = _setup_cases(root, config, folders)
    else:
        message = UNCONFIGURED.format(
            root=_tail(str(root)), config=_tail(config), problem=f" Problem: {problem}.",
        )
    # UNAVAILABLE must be retryable under the CKS schema; the text says waiting will not help.
    return _failure(request_id, "UNAVAILABLE", message, retryable=True)


class _UnconfiguredFacade:
    def __init__(self, root: Path, problem: str | None = None, folders: Sequence[Path] = ()) -> None:
        self.root = root
        self.problem = problem
        self.folders = folders

    def init(self, request_id: str) -> dict:
        return _unconfigured(request_id, self.root, self.problem, self.folders)

    def legacy_paths(self, scope_ids, namespace=None) -> None:
        return None

    def embed(self, scope_ids, namespace=None) -> None:
        return None

    def unpublish(self, root_id, relative_path, *, scope_ids=None, namespace=None) -> None:
        return None

    def dispatch(self, operation: str, request: dict) -> dict:
        return self.init(request["request_id"])


def open_evidence(root: Path) -> LocalEvidence | _UnconfiguredFacade:
    """Resolve the configured application facade for the D6 data-root selector."""
    from cognia.application import evidence, evidence_config
    from cognia.application.policy_config import PolicyConfigError
    from cognia.application.private_folders import FolderNotPrivate

    try:
        facade = evidence.open_evidence(root, preserve_storage_faults=True, check_local_folders=True)
    except FolderNotPrivate:
        raise
    except PolicyConfigError as exc:
        return _UnconfiguredFacade(root, str(exc))
    return facade or _UnconfiguredFacade(root, *evidence_config.lookup(root))


def _batch_capture(facade: LocalEvidence | _UnconfiguredFacade) -> Callable[[dict], dict]:
    """Dispatch the captures of one command, so that a refusal also tells about its earlier items."""
    saved = False

    def capture(request: dict) -> dict:
        nonlocal saved
        result = facade.dispatch("capture", request)
        error = result.get("error") or {}
        early = error.get("safe_message") == schema_refusal.message()
        if early and saved:
            return {**result, "error": {**error, "safe_message": schema_refusal.message(saved=True)}}
        saved = saved or not early  # any other outcome may have left committed changes
        return result

    return capture


def _reindex(args: Namespace, request_id: str) -> dict:
    facade = open_evidence(Path(args.data_root))
    scopes = args.scope_ids or ["local"]
    try:
        pending = facade.legacy_paths(scopes, args.namespace)
    except PermissionError as exc:
        if getattr(exc, "winerror", None) in (32, 33):
            raise
        return _failure(request_id, "DENIED", "Only the owner can reindex sources in its granted scopes.")
    except TimeoutError:
        return _failure(request_id, "UNAVAILABLE", "Reindex could not finish. Run it again.", retryable=True)
    if pending is None:
        return _unconfigured(request_id, Path(args.data_root), getattr(facade, "problem", None),
                             getattr(facade, "folders", ()))
    reindexed: list[str] = []
    failed: list[dict] = []
    skipped: list[str] = []
    capture = _batch_capture(facade)
    for n, (sid, root_id, rel) in enumerate(pending, 1):
        if rel is None:
            skipped.append(sid)
            continue
        ns = Namespace(**{**vars(args), "operation": "capture", "root_id": root_id,
                          "relative_path": rel, "idempotency_key": f"reindex:{request_id}-{n}"})
        req = _request(ns, f"{request_id}-{n}", _payload(ns))
        try:
            cks.validate_request("capture", req)
        except cks.ContractViolation:
            failed.append({"id": sid, "code": "INVALID_REQUEST"})
            continue
        out = capture(req)
        try:
            cks.validate_result("capture", out)
            valid = True
        except cks.ContractViolation:
            valid = False
        if valid and out["status"] in ("ACCEPTED", "OK"):
            reindexed.append(sid)
        else:
            error = out.get("error") or {}
            row = {"id": sid, "code": error.get("code") or out.get("status") or "INVALID_RESULT"}
            if schema_refusal.recognized(error.get("safe_message")):
                row["safe_message"] = error["safe_message"]
            failed.append(row)
    # Running it again cannot solve a refusal of newer data, so a failed recount must not replace the report on it.
    refused = any("safe_message" in row for row in failed)
    try:
        after = facade.legacy_paths(scopes, args.namespace)
    except Exception as exc:
        if refused:
            after = None
        elif isinstance(exc, TimeoutError):
            return _failure(request_id, "UNAVAILABLE", "Reindex could not finish. Run it again.", retryable=True)
        else:
            raise
    if after is None and not refused:
        return _unconfigured(request_id, Path(args.data_root), getattr(facade, "problem", None),
                             getattr(facade, "folders", ()))
    remaining = None if after is None else sum(1 for _sid, _root, rel in after if rel is not None)
    return _result(request_id, "OK", {
        "reindexed": reindexed, "failed": failed, "skipped": skipped, "remaining": remaining,
    }, None)


def _embed(args: Namespace, request_id: str) -> dict:
    from cognia.application.semantic_model import SemanticUnavailable

    facade = open_evidence(Path(args.data_root))
    scopes = args.scope_ids or ["local"]
    try:
        report = facade.embed(scopes, args.namespace)
    except PermissionError as exc:
        if getattr(exc, "winerror", None) in (32, 33):
            raise
        if exc.errno is not None:  # a model file held open by another process, not a refused caller
            return _failure(request_id, "UNAVAILABLE", "Embed could not finish. Run it again.", retryable=True)
        return _failure(request_id, "DENIED", "Only the owner can embed sources in its granted scopes.")
    except ValueError as exc:
        if str(exc) != "UNSUPPORTED_CAPABILITY":
            raise
        return _failure(request_id, "UNSUPPORTED_CAPABILITY", "Search by meaning is not enabled for this service.")
    except SemanticUnavailable:
        return _failure(request_id, "UNAVAILABLE",
                        "The model is not available. Install and pin it, then run again.", retryable=True)
    except TimeoutError:
        return _failure(request_id, "UNAVAILABLE", "Embed could not finish. Run it again.", retryable=True)
    if report is None:
        return _failure(request_id, "UNAVAILABLE", "No evidence facade is configured.", retryable=True)
    return _result(request_id, "OK", report, None)


def _remove(args: Namespace, request_id: str) -> dict:
    from cognia.application.evidence import NamespaceBusy, SchemaNewer

    def again() -> dict:
        return _failure(request_id, "UNAVAILABLE", "Remove could not finish. Run it again.", retryable=True)

    facade = open_evidence(Path(args.data_root))
    try:
        removed = facade.unpublish(args.root_id, refusal.spell(args.relative_path),
                                   scope_ids=args.scope_ids or ["local"], namespace=args.namespace)
    except refusal.Refused as exc:
        return _failure(request_id, *refusal.explain(exc))
    except NamespaceBusy:  # a NotFound, so it comes first
        return again()
    except NotFound:
        return _failure(request_id, "NOT_FOUND", "Source not found.")
    except OSError as exc:  # includes TimeoutError
        message = _dispatch_storage_text(exc)
        if message is not None:
            return _failure(request_id, "UNAVAILABLE", message, retryable=True)
        if isinstance(exc, PermissionError) and exc.errno is None:
            return _failure(request_id, "DENIED", "Only the owner can remove sources in its granted scopes.")
        return again()
    except SchemaNewer as exc:  # a ValueError, so it comes first
        return _failure(request_id, "PERMANENT_FAILURE", schema_refusal.message(saved=exc.saved))
    except ValueError as exc:
        if str(exc) not in {"STALE_FENCE", "COMMITTED", "DEADLINE"}:  # a lost lease
            raise
        return again()
    except RuntimeError as exc:
        if not str(exc).startswith("rebuild required"):
            raise
        return _failure(request_id, *refusal.explain(refusal.Refused("REBUILD_REQUIRED")))
    if removed is None:
        return _unconfigured(request_id, Path(args.data_root), getattr(facade, "problem", None),
                             getattr(facade, "folders", ()))
    return _result(request_id, "OK", removed, None)


def _interactive_result(result: dict) -> dict:
    error = result["error"]
    if error is not None and error["code"] == "TIMEOUT":
        return {**result, "error": {**error, "safe_message": _PC_BUSY}}
    return result


def _folder(args: Namespace, request_id: str, root: Path) -> dict:
    from cognia.application import kb_folder
    from cognia.application.facade import _DENIED_TEXT

    def request_for(path: str, key: str, capture_id: str) -> dict:
        capture_args = Namespace(**(vars(args) | {"idempotency_key": key}))
        return _request(capture_args, capture_id, {"root_id": args.root_id, "relative_path": path},
                        interactive_capture=True)

    def invalid(capture_id: str) -> dict:
        return _failure(capture_id, "INVALID_REQUEST", "Invalid evidence request.")

    representative = request_for("folder.txt", f"folder:{request_id}-walk", request_id)
    try:
        cks.validate_request("capture", representative)
    except cks.ContractViolation:
        return invalid(request_id)
    facade = open_evidence(root)
    if isinstance(facade, _UnconfiguredFacade):
        return facade.dispatch("capture", representative)
    try:
        inventory = facade.folder_inventory(representative)
    except refusal.Refused as exc:
        return _failure(request_id, *refusal.explain(exc))
    except NotFound:
        return _failure(request_id, "NOT_FOUND", "Not found.")
    except TimeoutError as exc:
        if _dispatch_storage_text(exc) is not None:
            raise
        return _failure(request_id, "TIMEOUT", _PC_BUSY, retryable=True)
    except PermissionError as exc:
        if exc.errno is not None or _dispatch_storage_text(exc) is not None:
            raise
        return _failure(request_id, "DENIED", _DENIED_TEXT)

    dispatch = _batch_capture(facade)

    def capture(path: str, ordinal: int) -> dict:
        capture_id = uuid4().hex
        request = request_for(path, f"folder:{request_id}-{ordinal}", capture_id)
        try:
            cks.validate_request("capture", request)
        except cks.ContractViolation:
            return invalid(capture_id)
        result = _interactive_result(dispatch(request))
        cks.validate_result("capture", result)
        return result

    return _result(request_id, "OK", kb_folder.ingest_folder(inventory, capture), None)


def _ingest_advice(message: str, root_id: str, request_id: str, *, absolute_path: bool = False) -> str:
    placeholder = "<root-id>"
    root_id = next_command.word(redact(root_id), placeholder)
    if absolute_path and root_id == f'"{placeholder}"':
        message += f"\nReplace {placeholder} with the name of the import folder in the config file."
    command = f"cognia kb ingest --root-id {root_id}"
    return "\n".join((
        message,
        next_command.labelled(
            "One file (put its path inside the import folder in place of <path-under-the-import-root>):",
            f'{command} --relative-path "<path-under-the-import-root>" --idempotency-key add-{request_id}',
        ),
        next_command.labelled(
            "All new or changed files in the folder (changed files are added again, so their search results change):",
            command,
        ),
        "If your command used --data-root, put it and its value after cognia. "
        "Keep --namespace and each --scope-id you used, with their values, immediately after kb.",
    ))


def _capture_advice(result: dict, facade: LocalEvidence | _UnconfiguredFacade, root_id: str, request_id: str) -> dict:
    error = result["error"]
    if error is None or error["code"] != "NOT_FOUND":
        return result
    message = error["safe_message"]
    pair = error["code"], message
    if pair == refusal.explain(refusal.Refused("FILE_MISSING", root_id=root_id)):
        message = _ingest_advice(redact(message), root_id, request_id)
    elif message == "Not found.":
        selected_id = getattr(getattr(facade, "_config", None), "root_id", None)
        if selected_id is not None and selected_id != root_id:
            message = _ingest_advice(message, selected_id, request_id)
    return {**result, "error": {**error, "safe_message": message}}


def _dispatch(args: Namespace, request_id: str) -> dict:
    operation = args.operation
    root = Path(args.data_root)
    if operation == "reindex":
        result = _reindex(args, request_id)
        cks.validate("envelope.result", result)
        return result
    if operation == "embed":
        result = _embed(args, request_id)
        cks.validate("envelope.result", result)
        return result
    if operation == "remove":
        result = _remove(args, request_id)
        cks.validate("envelope.result", result)
        return result
    if operation == "init":
        result = open_evidence(root).init(request_id)
        cks.validate("envelope.result", result)
        return result

    if operation == "capture":
        if (args.relative_path is None) != (args.idempotency_key is None):
            return _failure(request_id, "INVALID_REQUEST", "Give both --relative-path and --idempotency-key, or neither.")
        if args.relative_path is None:
            result = _folder(args, request_id, root)
            cks.validate("envelope.result", result)
            return result
        # The contract takes one spelling only; a typed path is respelled, or refused with its reason.
        try:
            args.relative_path = refusal.spell(args.relative_path)
        except refusal.Refused as exc:
            code, message = refusal.explain(exc)
            if exc.reason == "PATH_ABSOLUTE":
                message = _ingest_advice(message, args.root_id, request_id, absolute_path=True)
            return _failure(request_id, code, message)
    request = _request(args, request_id, _payload(args), interactive_capture=operation == "capture")
    try:
        cks.validate_request(operation, request)
    except cks.ContractViolation:
        return _failure(request_id, "INVALID_REQUEST", "Invalid evidence request.")

    facade = open_evidence(root)
    deadline_ms = getattr(facade, "deadline_ms", None)
    if deadline_ms is not None:
        from cognia.application.guard import CAPPED_OPERATIONS

        if operation in CAPPED_OPERATIONS:
            request["deadline_at"] = _deadline(deadline_ms)
    result = facade.dispatch(operation, request)
    if operation == "capture":
        result = _capture_advice(_interactive_result(result), facade, args.root_id, request_id)
    cks.validate_result(operation, result)
    return result


def _serve_mcp(args: Namespace) -> int:
    import anyio

    from cognia.application.private_folders import FolderNotPrivate
    from cognia.mcp.stdio import READ_TOOLS, serve_stdio

    try:
        try:
            evidence = open_evidence(Path(args.data_root))
        except FolderNotPrivate as exc:
            print(f"error UNAVAILABLE: {exc.advice}", file=sys.stderr)
            return 1
        except OSError as exc:
            message = _dispatch_storage_text(exc)
            if message is None:
                raise
            print(f"error UNAVAILABLE: {message}", file=sys.stderr)
            return 1
        if isinstance(evidence, _UnconfiguredFacade):
            print("error UNAVAILABLE: " + evidence.init("")["error"]["safe_message"], file=sys.stderr)
            return 1
        anyio.run(serve_stdio, evidence, evidence.identity, READ_TOOLS)
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("error PERMANENT_FAILURE: Evidence service failed.", file=sys.stderr)
        return 1
    return 0


def _dispatch_storage_text(exc: Exception) -> str | None:
    if isinstance(exc, (OSError, sqlite3.Error)):
        from cognia.application.facade import classified_storage_text

        return classified_storage_text(exc)
    return None


def _local_failure(request_id: str, exc: Exception) -> dict | None:
    from cognia.application.private_folders import FolderNotPrivate

    message = exc.advice if isinstance(exc, FolderNotPrivate) else _dispatch_storage_text(exc)
    return None if message is None else _failure(request_id, "UNAVAILABLE", message, retryable=True)


def _schema_refusals(result: dict) -> list[str]:
    """The refusals of newer stored data in one result: its own, or one line for each file or source."""
    error = result["error"]
    if error is not None:
        return [error["safe_message"]] if schema_refusal.recognized(error["safe_message"]) else []
    data = result["data"] or {}
    files, failed = (rows if isinstance(rows := data.get(key), list) else [] for key in ("files", "failed"))
    items = [(row["path"], row.get("error") or {}) for row in files] + [(row["id"], row) for row in failed]
    return [f"{name}: {item['safe_message']}" for name, item in items
            if schema_refusal.recognized(item.get("safe_message"))]


def echo(result: dict, *, show_next: bool = False) -> None:
    # Unlike the advice below, these refusals also reach a redirected stderr.
    if refusals := _schema_refusals(result):
        print("\n".join(refusals), file=sys.stderr)
        return
    error = result["error"]
    if not sys.stderr.isatty():
        return
    if error is not None:
        message = error["safe_message"]
        if "\n" in message:
            print(message, file=sys.stderr)
    elif show_next and result["status"] == "OK":
        print("\n".join(result["data"]["next"]), file=sys.stderr)


def run(args: Namespace) -> int:
    if args.operation == "help":
        args.kb_help_parser.print_help()
        return 0
    if args.operation == "mcp":
        return _serve_mcp(args)
    request_id = uuid4().hex
    try:
        result = _dispatch(args, request_id)
        try:
            line = json.dumps(result, ensure_ascii=False, allow_nan=False)
            line.encode(getattr(sys.stdout, "encoding", None) or "utf-8")
        except UnicodeEncodeError:
            line = json.dumps(result, allow_nan=False)
    except Exception as exc:
        result = _local_failure(request_id, exc)
        if result is None:
            message = "Evidence dispatch failed."
            if (args.operation == "capture" and args.relative_path is None
                    and isinstance(exc, PermissionError) and exc.errno is not None):
                message = "Could not read this folder."
            print(f"error PERMANENT_FAILURE: {message}", file=sys.stderr)
            result = _failure(request_id, "PERMANENT_FAILURE", message)
        line = json.dumps(result)

    print(line)
    echo(result)
    if args.operation == "capture" and args.relative_path is None and result["status"] == "OK":
        counts = result["data"]["counts"]
        return int(bool(counts["failed"] or counts["not_run"]))
    if args.operation in ("reindex", "embed") and result["status"] == "OK" and (
            result["data"]["failed"] or result["data"]["remaining"]):
        return 1
    return 1 if result["status"] in ("FAILED", "CANCELLED") else 0
