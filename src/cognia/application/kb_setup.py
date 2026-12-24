"""Provision a private knowledge base and append its validated service entry."""

from __future__ import annotations

import json
import os
import tomllib
from contextlib import ExitStack, contextmanager
from pathlib import Path
from uuid import uuid4

from cognia.application import evidence_config
from cognia.application.facade import classified_storage_text
from cognia.application.next_command import set_home
from cognia.application.policy_config import PolicyConfigError, parse_policy_slo_config, service_config_path
from cognia.application.private_folders import FolderNotPrivate, check_config, problem
from cognia.application.redact import redact
from cognia.contracts.ports import NotFound
from cognia.storage import namespace, publish


_TEMPLATE = Path(__file__).with_name("service.example.toml")
_MARKER = ".cognia-root"
_INVALID_MARKER = "The documents marker is invalid. Choose a new folder."


class SetupRefused(ValueError):
    def __init__(self, message: str, *, code: str = "INVALID_REQUEST", retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.retryable = retryable


def _check_folder(folder: Path, *, allow_missing: bool = False) -> None:
    if (refusal := problem(folder, allow_missing=allow_missing)) is not None:
        raise SetupRefused(FolderNotPrivate(*refusal).advice)


def _absolute(path: Path) -> Path:
    if ".." in path.parts or (os.name == "nt" and any(
        part.endswith((" ", ".")) or ":" in part for part in path.absolute().parts[1:]
    )):
        raise SetupRefused("Choose a new folder.")
    return path.absolute()


def _config_error(exc: PolicyConfigError) -> SetupRefused:
    return SetupRefused("service.toml was not changed: " + redact(evidence_config.diagnostic(exc)))


def _validate(raw: bytes, locations: tuple[Path, Path], *, local_selector: Path | None = None):
    try:
        try:
            document = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            raise PolicyConfigError("INVALID_CONFIG_SYNTAX", "Invalid service TOML") from None
        settings = parse_policy_slo_config(document)
        return evidence_config.scan(
            locations, document.get("evidence", []), settings.slo,
            max_approval_ttl_seconds=settings.policy.approval_ttl_max_seconds, local_selector=local_selector,
        )
    except FolderNotPrivate as exc:
        raise SetupRefused(exc.advice) from None
    except PolicyConfigError as exc:
        raise _config_error(exc) from None


def _exclusive(path: Path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    return os.fdopen(fd, "wb")


def _check_file(path: Path) -> bool:
    if not publish._managed_exists(path):
        return False
    publish._qualify(path, directory=False)
    return True


@contextmanager
def _configuration(service_root: Path, documents: Path | None = None):
    location = service_config_path()
    if location is None:
        raise SetupRefused("Set COGNIA_SERVICE_CONFIG to the file to write.")
    given = _absolute(location)
    _check_folder(given.parent, allow_missing=True)
    roots = (service_root,) if documents is None else (service_root, documents)
    protected = (*roots, *(evidence_config.resolve_config_path(root) for root in roots))
    if any(given.is_relative_to(root) for root in protected):
        raise SetupRefused("service.toml was not changed: a data path lies inside a service_root or import root")

    namespace.prepare_data_root(given.parent)
    with ExitStack() as ownership:
        try:
            namespace._lock(ownership, given.parent, f".{given.name}.setup.lock")
        except namespace.NamespaceBusy:
            raise SetupRefused(
                "Another Cognia command is updating this config. Retry when it has finished.",
                code="UNAVAILABLE", retryable=True,
            ) from None
        previous = None
        try:
            exists = _check_file(given)
            resolved = evidence_config.resolve_config_path(given)
            if resolved != given:
                raise NotFound("Config alias")
            if exists:
                with publish._file(given, writable=False) as stream:
                    previous = stream.read()
        except NotFound:
            raise SetupRefused("service.toml was not changed: Config must be a private plain file.") from None
        locations = (given, resolved)
        requested = evidence_config.resolve_config_path(service_root)
        configs, disconnected = _validate(previous or b"", locations, local_selector=requested)
        if requested in disconnected:
            raise _config_error(PolicyConfigError("INVALID_CONFIG_TYPE", "evidence.import_roots"))
        yield given, locations, previous, configs.get(requested)


@contextmanager
def _staged_file(path: Path, content: bytes):
    stage = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    stream = _exclusive(stage)
    try:
        with stream:
            _check_file(stage)
            if stream.write(content) != len(content):
                raise OSError("Incomplete setup file write")
            stream.flush()
            os.fsync(stream.fileno())
        _check_file(stage)
        yield stage
    finally:
        stage.unlink(missing_ok=True)


def _append(
    path: Path, locations: tuple[Path, Path], previous: bytes | None, service_root: Path,
    entry_toml: str, new_file_prefix: bytes,
) -> None:
    prefix = new_file_prefix if previous is None else previous
    candidate = prefix + (b"\n" if prefix else b"") + entry_toml.encode("utf-8")
    configs, disconnected = _validate(candidate, locations)
    requested = evidence_config.resolve_config_path(service_root, strict=True)
    if requested not in configs:
        field = "import_roots" if requested in disconnected else "service_root"
        raise _config_error(PolicyConfigError("INVALID_CONFIG_TYPE", f"evidence.{field}"))
    with _staged_file(path, candidate) as stage:
        _check_file(path)
        os.replace(stage, path)


def _write_error(exc: OSError | NotFound) -> SetupRefused:
    if (message := classified_storage_text(exc)) is not None:
        return SetupRefused(message, code="UNAVAILABLE", retryable=True)
    return SetupRefused("Could not write service.toml. The previous file was kept.", code="PERMANENT_FAILURE")


def write_entry(service_root: Path, entry_toml: str, *, new_file_prefix: bytes = b"") -> bool:
    """Append a selectable entry atomically, preserving an existing selection."""
    try:
        service_root = _absolute(service_root)
        with _configuration(service_root) as (path, locations, previous, selected):
            if selected is not None:
                return False
            _append(path, locations, previous, service_root, entry_toml, new_file_prefix)
    except (OSError, NotFound) as exc:
        raise _write_error(exc) from None
    return True


def _check_marker(path: Path) -> bool:
    try:
        if not _check_file(path):
            return False
        with publish._file(path, writable=False) as stream:
            if 0 < len(stream.read(4097)) <= 4096:
                return True
    except NotFound:
        pass
    raise SetupRefused(_INVALID_MARKER)


def _check_layout(base: Path, service: Path, documents: Path) -> None:
    for folder in (base, service, documents):
        _check_folder(folder, allow_missing=True)
        if evidence_config.resolve_config_path(folder) != folder:
            raise SetupRefused(FolderNotPrivate(folder, "is a link or junction").advice)
    if not base.is_dir():
        return
    if documents.is_dir() and _check_marker(documents / _MARKER):
        if service.is_dir():
            return
        raise SetupRefused("Choose a new folder.")
    if any(child not in (service, documents) or any(child.iterdir()) for child in base.iterdir()):
        raise SetupRefused("Choose a new folder.")


def _make_layout(base: Path, service: Path, documents: Path) -> None:
    for folder in (base, service, documents):
        namespace.prepare_data_root(folder)
        _check_folder(folder)
    marker = documents / _MARKER
    with publish._directory(documents):
        publish._qualify_tree(documents)
        if not _check_marker(marker):
            with _staged_file(marker, b"cognia\n") as stage:
                try:
                    if os.name == "nt":
                        # Windows rename fails if the destination already exists.
                        os.rename(stage, marker)
                    else:
                        os.link(stage, marker)
                except FileExistsError:
                    if not _check_marker(marker):
                        raise SetupRefused(_INVALID_MARKER) from None


def _entry_text(service: Path, documents: Path) -> str:
    def quote(path: Path) -> str:
        return json.dumps(path.as_posix(), ensure_ascii=False).replace("\x7f", r"\u007f")

    return (
        f"[[evidence]]\nservice_root = {quote(service)}\n"
        'namespace = "local"\nactor = "service-user"\nscopes = ["local"]\nrole = "owner"\n'
        'policy_epoch = 1\npolicy = "local-evidence"\nprofile = "builtin-local"\nroot_id = "documents"\n'
        f"import_roots = {{ documents = {quote(documents)} }}\n"
    )


def setup(base: Path) -> dict:
    """Create or reuse a private single-file workflow without claiming a namespace."""
    if service_config_path() is None:
        raise SetupRefused("Set COGNIA_SERVICE_CONFIG to the file to write.")
    base = _absolute(base)
    service, documents = base / "service", base / "documents"
    try:
        _check_layout(base, service, documents)
        with _configuration(service, documents) as (path, locations, previous, selected):
            if selected is not None:
                identity = selected.identity
                if (identity.namespace != "local" or identity.role != "owner"
                        or "local" not in identity.effective_scope_ids or selected.root_id != "documents"
                        or selected.registered_roots.get(("local", "documents"))
                        != evidence_config.resolve_config_path(documents)):
                    raise SetupRefused("This service_root already has different settings. Choose a new folder.")
                try:
                    check_config(selected, service)
                except FolderNotPrivate as exc:
                    raise SetupRefused(exc.advice) from None
            _make_layout(base, service, documents)
            if selected is None:
                _append(path, locations, previous, service, _entry_text(service, documents), _TEMPLATE.read_bytes())
    except (OSError, NotFound) as exc:
        raise _write_error(exc) from None
    return {
        "service_root": str(service), "documents": str(documents), "config": str(path),
        "config_written": selected is None,
        "next": [
            set_home(service) or "Set COGNIA_HOME to the service folder inside the folder you just set up.",
            f'Save "Check the watermark." as UTF-8 notes.txt under "{documents}".',
            "cognia kb ingest --root-id documents --relative-path notes.txt --idempotency-key first",
            "cognia kb search watermark",
            "If this account already uses another knowledge base, switching to this one requires kb rebind (supplied by BACKUP).",
        ],
    }
