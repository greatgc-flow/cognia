"""Operator-provisioned configuration for the built-in local evidence service."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from cognia.application.guard import Policy
from cognia.compiler.spans import SpanBatch
from cognia.contracts import cks
from cognia.contracts.ports import AuthorityContext, RefV1


_FIELDS = {
    "service_root", "namespace", "actor", "scopes", "role", "policy_epoch",
    "policy", "root_id", "import_roots", "profile",
}
_ROUTE_REFS: dict[str, tuple[str | None, ...]] = {
    "capture": (None, "source_version", "receipt"),
    "doctor": (None,),
    "status": (None, "source_version"),
    "search": (None, "source_version", "span"),
    "trace": ("source_version", "span"),
}
_PARSER_FP = sha256(b"builtin-local: UTF-8 line spans with endings, v1").hexdigest()


@dataclass(frozen=True)
class _LocalEvidencePolicy:
    identity: AuthorityContext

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


def _service_file() -> Path | None:
    override = os.environ.get("COGNIA_SERVICE_CONFIG")
    if override is not None:
        return Path(override) if override else None
    local_app_data = os.environ.get("LOCALAPPDATA")
    return Path(local_app_data) / "cognia" / "service.toml" if local_app_data else None


def _absolute_path(value: str, *, existing_directory: bool = False) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise ValueError
    canonical = path.resolve(strict=existing_directory)
    if existing_directory and not canonical.is_dir():
        raise ValueError
    return canonical


def _entry(fields: object) -> _LocalEvidenceConfig:
    if not isinstance(fields, dict) or fields.keys() != _FIELDS:
        raise ValueError
    if (fields["profile"] != "builtin-local" or fields["policy"] != "local-evidence"
            or fields["role"] not in ("owner", "reader")
            or type(fields["policy_epoch"]) is not int or fields["policy_epoch"] < 1):
        raise ValueError
    namespace, root_id = fields["namespace"], fields["root_id"]
    cks.validate("common#NamespaceId", namespace)
    cks.validate("common#OpaqueId", fields["actor"])
    cks.validate("common#OpaqueId", root_id)
    cks.validate("common#ScopeIds", fields["scopes"])
    imports = fields["import_roots"]
    if not isinstance(imports, dict) or root_id not in imports:
        raise ValueError
    registered = {}
    for name, directory in imports.items():
        cks.validate("common#OpaqueId", name)
        registered[namespace, name] = _absolute_path(directory, existing_directory=True)
    identity = AuthorityContext(
        fields["actor"], namespace, tuple(fields["scopes"]), None, fields["role"], fields["policy_epoch"],
    )
    return _LocalEvidenceConfig(
        _absolute_path(fields["service_root"]), identity, _LocalEvidencePolicy(identity), root_id, registered,
    )


def load(data_root: Path) -> _LocalEvidenceConfig | None:
    """Load the sole matching entry, failing closed on invalid provisioning."""
    try:
        location = _service_file()
        if location is None:
            return None
        requested = data_root.resolve()
        source = location.resolve(strict=True)
        locations = (location.absolute(), source)
        if any(path.is_relative_to(requested) for path in locations):
            return None
        with source.open("rb") as stream:
            entries = tomllib.load(stream).get("evidence", [])
        if not isinstance(entries, list):
            return None
        configs = {}
        for fields in entries:
            config = _entry(fields)
            root = config.service_root
            protected_roots = (root, *config.registered_roots.values())
            if root in configs or any(path.is_relative_to(base) for path in locations for base in protected_roots):
                return None
            configs[root] = config
        return configs.get(requested)
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
