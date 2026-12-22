"""CKS v1 contract loader: JSON Schema validation by operation name (W0-A, FROZEN_CANDIDATE).

Pure: reads only the packaged contract files under ``contracts/cks/v1`` and verifies them
against a release-pinned ``MANIFEST.json`` (sha256) before use. No network, no adapters.

Schema names are ``"<stem>"`` (e.g. ``"search.request"``) or ``"<stem>#<Def>"`` (e.g.
``"common#RefV1"``, ``"rev5_base#Anchor"``). A schema pass is shape validity only; business
invariants are application oracles (Rev.5 §24.2, G0_REVIEW DTO-07).

Regex semantics follow ECMA-262 as JSON Schema 2020-12 requires: ``$`` means end of input
(Python's ``$`` would also accept a trailing newline), ``\\d``/``\\w`` are ASCII. Only the
``date-time`` format is asserted, and only in UTC ``Z`` form (Rev.5 §21.1, §7.4.1).

``jsonschema`` (with ``referencing``) is imported lazily; it is not yet a declared runtime
dependency (decision pending with the contract owner).
"""
from __future__ import annotations

import datetime as _dt
import functools
import hashlib
import json
import re
import stat
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable

CONTRACT = "cks/1"
STATUS = "FROZEN_CANDIDATE"
REQUEST_VERSION = "1.0"
RESULT_VERSION = "1.1"
_MANIFEST_SHA256 = "0692cf7b9c2dd45cae0e521c38de7e055389a3f30401827804a0d714cdb00ada"
_UTC = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z\Z", re.ASCII)


class ContractIntegrityError(RuntimeError):
    """Contract files do not match MANIFEST.json (missing, extra or altered file)."""


class ContractViolation(ValueError):
    """An instance does not satisfy its contract schema. ``errors`` holds safe messages."""

    def __init__(self, schema: str, errors: list[str]):
        super().__init__(f"{schema}: {len(errors)} contract violation(s)")
        self.schema = schema
        self.errors = errors


def default_root() -> Path:
    module_path = Path(__file__).resolve()
    packaged_root = module_path.parent / "cks" / "v1"
    if packaged_root.exists():
        return packaged_root
    return module_path.parents[3] / "contracts" / "cks" / "v1"


def _ecma_pattern(pattern: str) -> str:
    """Translate ECMA-262 end anchors: unescaped ``$`` outside a class becomes ``\\Z``."""
    out, i, in_class = [], 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern):
            out.append(pattern[i: i + 2])
            i += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
        elif ch == "$":
            ch = r"\Z"
        out.append(ch)
        i += 1
    return "".join(out)


@functools.lru_cache(maxsize=512)
def _compiled(pattern: str) -> re.Pattern[str]:
    return re.compile(_ecma_pattern(pattern), re.ASCII)


def _is_utc_datetime(value: object) -> bool:
    if not isinstance(value, str):
        return True
    if not _UTC.match(value):
        return False
    try:
        _dt.datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return False
    return True


def _entry_mode(path: Path) -> int:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise ContractIntegrityError("symlinks and reparse points are forbidden in contract paths")
    return info.st_mode


def _inventory(root: Path, resolved_root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    directories = [root]
    while directories:
        for entry in directories.pop().iterdir():
            mode = _entry_mode(entry)
            resolved = entry.resolve(strict=True)
            if not resolved.is_relative_to(resolved_root):
                raise ContractIntegrityError("contract path escapes the trusted root")
            if stat.S_ISDIR(mode):
                directories.append(entry)
            elif stat.S_ISREG(mode):
                files[entry.relative_to(root).as_posix()] = resolved
            else:
                raise ContractIntegrityError("unsupported contract file type")
    return files


def _schema_pointer(path: Iterable[int | str]) -> str:
    components = (str(part).replace("~", "~0").replace("/", "~1") for part in path)
    return "#" + "".join(f"/{component}" for component in components)


class Contracts:
    """Integrity-checked CKS v1 contract set."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root is not None else default_root()
        try:
            self._docs = self._load_verified()
        except OSError:
            raise ContractIntegrityError("unable to read contract files") from None
        self._index: dict[str, Any] = self._docs["operations.json"]
        self._validators: dict[str, Any] = {}
        self._registry = None
        self._cls = None

    # -- integrity -------------------------------------------------------------------------
    def _load_verified(self) -> dict[str, Any]:
        root = self.root.absolute()
        for path in reversed(root.parents):
            _entry_mode(path)
        if not stat.S_ISDIR(_entry_mode(root)):
            raise ContractIntegrityError("contract root must be a directory")
        files = _inventory(root, root.resolve(strict=True))
        manifest_path = files.pop("MANIFEST.json", None)
        if manifest_path is None:
            raise ContractIntegrityError("MANIFEST.json missing")
        manifest_bytes = manifest_path.read_bytes()
        if hashlib.sha256(manifest_bytes).hexdigest() != _MANIFEST_SHA256:
            raise ContractIntegrityError("release MANIFEST.json sha256 mismatch")
        manifest = json.loads(manifest_bytes)
        if manifest.get("algorithm") != "sha256" or manifest.get("contract") != CONTRACT:
            raise ContractIntegrityError("unsupported manifest")
        listed: dict[str, str] = manifest.get("files", {})
        if listed.keys() != files.keys():
            raise ContractIntegrityError("file set differs from manifest")
        docs: dict[str, Any] = {}
        for rel, digest in listed.items():
            data = files[rel].read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ContractIntegrityError(f"sha256 mismatch: {rel}")
            docs[rel] = json.loads(data.decode("utf-8"))
        return docs

    # -- schema access ---------------------------------------------------------------------
    @property
    def index(self) -> dict[str, Any]:
        return deepcopy(self._index)

    def operations(self) -> list[str]:
        return list(self._index["operations"])

    def mcp_tools(self) -> list[str]:
        return list(self._index["mcp_tools"])

    def schema_names(self) -> list[str]:
        return sorted(rel[: -len(".schema.json")] for rel in self._docs if rel.endswith(".schema.json"))

    def _document(self, stem: str) -> dict[str, Any]:
        try:
            return self._docs[f"{stem}.schema.json"]
        except KeyError:
            raise KeyError(f"unknown contract schema: {stem}") from None

    def schema(self, name: str) -> dict[str, Any]:
        return deepcopy(self._schema(name))

    def _schema(self, name: str) -> dict[str, Any]:
        stem, _, definition = name.partition("#")
        doc = self._document(stem)
        if not definition:
            return doc
        if definition not in doc.get("$defs", {}):
            raise KeyError(f"unknown contract definition: {name}")
        return {"$ref": f"{doc['$id']}#/$defs/{definition}"}

    def _build(self):
        from jsonschema import Draft202012Validator, FormatChecker, ValidationError
        from jsonschema.validators import extend
        from referencing import Registry
        from referencing.jsonschema import DRAFT202012

        def pattern(validator, patrn, instance, schema):
            if validator.is_type(instance, "string") and not _compiled(patrn).search(instance):
                yield ValidationError("Value does not match the required pattern")

        resources = [(doc["$id"], DRAFT202012.create_resource(doc))
                     for rel, doc in self._docs.items() if rel.endswith(".schema.json")]
        self._registry = Registry().with_resources(resources)
        self._cls = extend(Draft202012Validator, {"pattern": pattern})
        checker = FormatChecker(formats=())
        checker.checks("date-time")(_is_utc_datetime)
        self._checker = checker

    def _validator(self, name: str):
        if name not in self._validators:
            schema = self._schema(name)
            if self._cls is None:
                self._build()
            if "#" in name:
                schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
            self._validators[name] = self._cls(schema, registry=self._registry, format_checker=self._checker)
        return self._validators[name]

    # -- validation ------------------------------------------------------------------------
    def errors(self, name: str, instance: Any) -> list[str]:
        # Schema paths contain keywords and names from the verified schema.
        return sorted(
            f"{_schema_pointer(error.absolute_schema_path)}: Contract constraint failed"
            for error in self._validator(name).iter_errors(instance)
        )

    def is_valid(self, name: str, instance: Any) -> bool:
        return self._validator(name).is_valid(instance)

    def validate(self, name: str, instance: Any) -> None:
        errs = self.errors(name, instance)
        if errs:
            raise ContractViolation(name, errs)

    def _stem(self, op_or_tool: str, kind: str) -> str:
        if op_or_tool in self._index["operations"]:
            return self._index["operations"][op_or_tool][f"{kind}_schema"]
        if op_or_tool in self._index["mcp_tools"]:
            return self._index["mcp_tools"][op_or_tool][f"{kind}_schema"]
        raise KeyError(f"unknown operation: {op_or_tool}")

    def validate_request(self, op_or_tool: str, instance: Any) -> None:
        self.validate(self._stem(op_or_tool, "request"), instance)

    def validate_result(self, op_or_tool: str, instance: Any) -> None:
        self.validate(self._stem(op_or_tool, "result"), instance)


@functools.lru_cache(maxsize=1)
def default() -> Contracts:
    return Contracts()


def operations() -> list[str]:
    return default().operations()


def schema(name: str) -> dict[str, Any]:
    return default().schema(name)


def errors(name: str, instance: Any) -> list[str]:
    return default().errors(name, instance)


def is_valid(name: str, instance: Any) -> bool:
    return default().is_valid(name, instance)


def validate(name: str, instance: Any) -> None:
    default().validate(name, instance)


def validate_request(op_or_tool: str, instance: Any) -> None:
    default().validate_request(op_or_tool, instance)


def validate_result(op_or_tool: str, instance: Any) -> None:
    default().validate_result(op_or_tool, instance)
