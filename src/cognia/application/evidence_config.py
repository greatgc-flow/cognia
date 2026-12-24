"""Operator-provisioned configuration for the built-in local evidence service."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path

from cognia.application.guard import Policy
from cognia.application.policy_config import PolicyConfigError, SloConfig
from cognia.application.private_folders import FolderNotPrivate, _FolderProblem, directory_prefix
from cognia.compiler.spans import SpanBatch
from cognia.compiler.wiki import WikiMaintenancePlan, plan_wiki_maintenance
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, RefV1
from cognia.domain.review import validate_review
from cognia.retrieval.semantic import DEFAULT_FLOOR, SemanticSettings
from cognia.storage.faults import storage_fault


_FIELDS = {
    "service_root", "namespace", "actor", "scopes", "role", "policy_epoch",
    "policy", "root_id", "import_roots", "profile",
}
_OPTIONAL_FIELDS = {"semantic_profile", "semantic_floor"}
_ROUTE_REFS: dict[str, tuple[str | None, ...]] = {
    "capture": (None, "source_version", "receipt"),
    "doctor": (None,),
    "status": (None, "source_version"),
    "search": (None, "source_version", "span"),
    "trace": ("source_version", "span"),
    "read": ("span", "source_version"),
    "context": (None, "span", "source_version"),
    "capabilities": (None,),
}
_PARSER_FP = sha256(b"builtin-local: UTF-8 line spans with endings, v1").hexdigest()
NO_ENTRY = "no [[evidence]] entry has service_root = this data root"


@dataclass(frozen=True)
class _LocalEvidencePolicy:
    identity: AuthorityContext
    slo: SloConfig

    def authorize(self, actor: str, action: str, ref: RefV1 | None, epoch: int) -> bool:
        identity = self.identity
        if actor != identity.actor_ref or epoch != identity.policy_epoch:
            return False
        if action == "capture" and identity.role != "owner":
            return False
        if ref is not None and ref["namespace"] != identity.namespace:
            return False
        kind = None if ref is None else ref["kind"]
        return kind in _ROUTE_REFS.get(action, ())


@dataclass
class _LocalEvidenceConfig:
    service_root: Path
    identity: AuthorityContext
    policy: Policy
    root_id: str
    registered_roots: Mapping[tuple[str, str], Path]
    parser_fp: str = _PARSER_FP
    model_profiles: Sequence[object] = ()
    validate_review: Callable[..., str] = validate_review
    plan_wiki_maintenance: Callable[..., WikiMaintenancePlan] = plan_wiki_maintenance
    max_approval_ttl_seconds: int | None = field(kw_only=True)
    semantic: SemanticSettings | None = field(default=None, kw_only=True)
    declared_folders: tuple[Path, ...] = field(default=(), kw_only=True)

    def current_epoch(self, namespace: str) -> int:
        return self.identity.policy_epoch if namespace == self.identity.namespace else 0

    @staticmethod
    def parse(raw: bytes) -> Sequence[tuple[int, int]]:
        ranges = []
        start = 0
        for line in raw.splitlines(keepends=True):
            end = start + len(line)
            ranges.append((start, end))
            start = end
        return ranges

    @staticmethod
    def run_batch(handler: str, payload: bytes) -> bytes:
        if handler != "evidence":
            raise ValueError("UNSUPPORTED_CAPABILITY")
        return payload

    @staticmethod
    def render(batch: SpanBatch, pieces: Sequence[bytes]) -> tuple[Mapping[int, str], Mapping[str, bytes]]:
        source = batch.source
        units = {}
        text = []
        for span, piece in zip(batch.primary, pieces, strict=True):
            if span.disposition == "text":
                units[span.start_byte] = f"{source['id']}-{source['revision']}-{span.start_byte}"
                text.append(piece)
        # Publication requires both artifacts. The evidence-only profile has no embeddings.
        return units, {"wiki.md": b"".join(text), "dense.bin": b""}


def resolve_config_path(path: Path, *, strict: bool = False) -> Path:
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as exc:
        if strict or storage_fault(exc):
            raise
    return path.resolve()


def _absolute_path(value: str, *, existing_directory: bool = False) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError
    canonical = resolve_config_path(path, strict=existing_directory)
    if existing_directory and not stat.S_ISDIR(canonical.stat().st_mode):
        raise NotADirectoryError
    return canonical


def _bad(field_name: str, code: str = "INVALID_CONFIG_TYPE") -> PolicyConfigError:
    return PolicyConfigError(code, f"evidence.{field_name}")


def _checked(schema: str, value: object, field_name: str) -> None:
    try:
        cks.validate(schema, value)
    except (cks.ContractViolation, TypeError, ValueError):
        raise _bad(field_name) from None


def _folder(value: object, field_name: str, *, existing_directory: bool = False) -> Path:
    try:
        if not isinstance(value, str):
            raise ValueError
        return _absolute_path(value, existing_directory=existing_directory)
    except (OSError, RuntimeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        raise _bad(field_name) from None


def _semantic(fields: Mapping[str, object]) -> SemanticSettings | None:
    if "semantic_profile" not in fields:
        if "semantic_floor" in fields:
            raise _bad("semantic_floor")
        return None
    profile = fields["semantic_profile"]
    if profile != "e5-small":
        raise _bad("semantic_profile")
    floor = fields.get("semantic_floor", DEFAULT_FLOOR)
    if type(floor) is not float:
        raise _bad("semantic_floor")
    if not 0 < floor < 1:
        raise _bad("semantic_floor", "OUT_OF_RANGE")
    return SemanticSettings(profile, floor)


def _entry(
    fields: object, slo: SloConfig, *, max_approval_ttl_seconds: int | None,
    missing_imports: set[Path] | None = None,
    import_problems: list[tuple[Path, str]] | None = None,
) -> _LocalEvidenceConfig:
    """Build one entry; a refusal names the field path (never a value) in a PolicyConfigError."""
    if not isinstance(fields, dict):
        raise PolicyConfigError("INVALID_CONFIG_TYPE", "evidence")
    unknown = sorted(str(key) for key in fields.keys() - _FIELDS - _OPTIONAL_FIELDS)
    if unknown:
        raise _bad(unknown[0][:40], "UNKNOWN_CONFIG_KEY")
    missing = sorted(_FIELDS - fields.keys())
    if missing:
        raise _bad(missing[0])
    for name, allowed in (("profile", ("builtin-local",)), ("policy", ("local-evidence",)),
                          ("role", ("owner", "reader"))):
        if fields[name] not in allowed:
            raise _bad(name)
    if type(fields["policy_epoch"]) is not int:
        raise _bad("policy_epoch")
    if fields["policy_epoch"] < 1:
        raise _bad("policy_epoch", "OUT_OF_RANGE")
    namespace, root_id = fields["namespace"], fields["root_id"]
    _checked("common#NamespaceId", namespace, "namespace")
    _checked("common#OpaqueId", fields["actor"], "actor")
    _checked("common#OpaqueId", root_id, "root_id")
    _checked("common#ScopeIds", fields["scopes"], "scopes")
    imports = fields["import_roots"]
    if not isinstance(imports, dict) or root_id not in imports:
        raise _bad("import_roots")
    registered = {}
    for name, directory in imports.items():
        _checked("common#OpaqueId", name, "import_roots")
        registered[namespace, name] = _import_folder(directory, missing_imports, import_problems)
    identity = AuthorityContext(
        fields["actor"], namespace, tuple(fields["scopes"]), None, fields["role"], fields["policy_epoch"],
    )
    service_root = _folder(fields["service_root"], "service_root")
    return _LocalEvidenceConfig(
        service_root, identity, _LocalEvidencePolicy(identity, slo), root_id,
        registered, max_approval_ttl_seconds=max_approval_ttl_seconds, semantic=_semantic(fields),
        declared_folders=(Path(fields["service_root"]), *(Path(directory) for directory in imports.values())),
    )


def _import_folder(
    value: object, missing_imports: set[Path] | None, import_problems: list[tuple[Path, str]] | None,
) -> Path:
    if missing_imports is None:
        return _folder(value, "import_roots", existing_directory=True)
    if not isinstance(value, str) or not (declared := Path(value)).is_absolute():
        raise _bad("import_roots")
    try:
        try:
            return _absolute_path(value, existing_directory=True)
        except FileNotFoundError:
            _, missing = directory_prefix(declared)
            if missing is None or missing == Path(declared.anchor) or ".." in declared.parts:
                raise ValueError
            canonical = resolve_config_path(declared)
            missing_imports.add(canonical)
            return canonical
        except (PermissionError, NotADirectoryError) as exc:
            if import_problems is None or storage_fault(exc):
                raise
            directory_prefix(declared)
            reason = "is not a folder" if isinstance(exc, NotADirectoryError) else "has permissions Cognia cannot read"
            raise _FolderProblem(declared, reason) from exc
    except _FolderProblem as exc:
        if import_problems is None or ".." in declared.parts:
            raise _bad("import_roots") from None
        import_problems.append((exc.folder, exc.reason))
        # Only used for containment while validating a local refusal.
        return declared
    except (OSError, RuntimeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        raise _bad("import_roots") from None


def scan(
    locations: tuple[Path, Path], entries: object, slo: SloConfig, *, max_approval_ttl_seconds: int | None,
    local_selector: Path | None = None,
) -> tuple[dict[Path, _LocalEvidenceConfig], set[Path]]:
    """Validate all entries before returning a selection or raising a local folder refusal."""
    if not isinstance(entries, list):
        raise PolicyConfigError("INVALID_CONFIG_TYPE", "evidence")
    configs: dict[Path, _LocalEvidenceConfig] = {}
    disconnected: set[Path] = set()
    selected_problem = None
    for fields in entries:
        missing: set[Path] = set()
        problems: list[tuple[Path, str]] | None = [] if local_selector is not None else None
        config = _entry(
            fields, slo, max_approval_ttl_seconds=max_approval_ttl_seconds,
            missing_imports=missing, import_problems=problems,
        )
        root = config.service_root
        if problems:
            if root != local_selector:
                raise _bad("import_roots")
            selected_problem = problems[0]
        if root in configs or root in disconnected:
            raise PolicyConfigError("DUPLICATE_SERVICE_ROOT", "two [[evidence]] entries share one service_root")
        protected = (root, *config.registered_roots.values(),
                     *(Path(os.path.abspath(path)) for path in config.declared_folders))
        if any(path.is_relative_to(base) for path in locations for base in protected):
            raise PolicyConfigError("EVIDENCE_CONFIG_LOCATION", "a data path lies inside a service_root or import root")
        if missing:
            disconnected.add(root)
        else:
            configs[root] = config
    if selected_problem is not None:
        raise FolderNotPrivate(*selected_problem)
    return configs, disconnected


def diagnostic(exc: PolicyConfigError) -> str:
    if exc.code in {"DUPLICATE_SERVICE_ROOT", "EVIDENCE_CONFIG_LOCATION"}:
        return str(exc).removeprefix(exc.code + ": ")
    return str(exc)


def load(data_root: Path) -> _LocalEvidenceConfig | None:
    """Load the sole matching entry, failing closed on invalid provisioning."""
    from cognia.application.wiring import load_evidence_config

    from cognia.application.policy_config import PolicyConfigError

    try:
        return load_evidence_config(data_root)
    except PolicyConfigError as exc:
        if exc.code == "INVALID_CONFIG_SYNTAX":
            return None
        raise


def diagnose(data_root: Path, *, check_local_folders: bool = False) -> str | None:
    """Name why no entry serves `data_root`: `CODE: field or rule`, never a value; None if nothing to name."""
    return lookup(data_root, check_local_folders=check_local_folders)[0]


def lookup(data_root: Path, *, check_local_folders: bool = False) -> tuple[str | None, list[Path]]:
    """Diagnose the selection and list existing service folders when no entry matches."""
    from cognia.application.policy_config import parse_policy_slo_config, service_config_path
    from cognia.application.wiring import _service_config_locations, read_service_document

    location = service_config_path()
    if location is None:
        return None, []
    try:
        document = read_service_document(resolve_config_path(Path(location)))
        settings = parse_policy_slo_config(document)
        entries = document.get("evidence", [])
        if not entries:
            return None, []
        requested = resolve_config_path(data_root)
        locations = _service_config_locations(location, data_root)
        configs, disconnected = scan(
            locations, entries, settings.slo, max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds,
            local_selector=requested if check_local_folders else None,
        )
    except FolderNotPrivate:
        raise
    except PolicyConfigError as exc:
        return diagnostic(exc), []
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        return None, []
    if requested in disconnected:
        return str(_bad("import_roots")), []
    if requested in configs:
        return None, []
    folders = []
    for root in sorted(configs.keys() | disconnected):
        try:
            if stat.S_ISDIR(root.stat().st_mode):
                folders.append(root)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            if storage_fault(exc):
                raise
            return NO_ENTRY, []
    return NO_ENTRY, folders


def provision(
    requested: Path, locations: tuple[Path, Path], entries: object, slo: SloConfig,
    *, max_approval_ttl_seconds: int | None,
) -> _LocalEvidenceConfig | None:
    try:
        configs, _ = scan(locations, entries, slo, max_approval_ttl_seconds=max_approval_ttl_seconds)
        return configs.get(requested)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        if storage_fault(exc):
            raise
        return None
