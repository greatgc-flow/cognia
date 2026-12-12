"""Derive configs/splits, license and gating from a Hub file listing + card (no scripts run)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from cognia.contracts.lab import HubCatalog, PinnedRepo

DATA_EXTS = {".parquet", ".jsonl", ".csv", ".tsv", ".txt"}
_SHARD = re.compile(r"-\d{3,}(?:-of-\d{3,})?$")
_SPLIT_DIRS = {"train", "test", "validation", "valid", "dev", "val"}
_ARTIFACT_DIRS = {"doc", "docs", "documentation", "license", "licenses", "licence", "licences"}
_ARTIFACT_NAMES = _ARTIFACT_DIRS | {"copying", "notice", "copyright", "changelog", "authors", "contributing"}


@dataclass(frozen=True)
class DatasetInspection:
    status: str  # SUPPORTED | UNSUPPORTED | BLOCKED
    configs: dict[str, tuple[str, ...]] = field(default_factory=dict)
    files: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    license: str | None = None
    gated: bool = False
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    remediation: tuple[str, ...] = ()


def _split_of(stem: str) -> str:
    return _SHARD.sub("", stem)


def _classify(path: str) -> tuple[str, str] | None:
    parts = path.split("/")
    name = parts[-1]
    dot = name.rfind(".")
    if dot <= 0 or name[dot:].lower() not in DATA_EXTS:
        return None
    stem = name[:dot].lower()
    if (stem.startswith("readme") or re.split(r"[-_. ]", stem, maxsplit=1)[0] in _ARTIFACT_NAMES
            or any(part.lower() in _ARTIFACT_DIRS for part in parts[:-1])):
        return None
    dirs = parts[:-1]
    if dirs and dirs[0] == "data":
        dirs = dirs[1:]
    split = _split_of(name[:dot])
    if dirs and dirs[-1] in _SPLIT_DIRS and len(dirs) <= 2:  # <config>/<split>/part.ext
        split, dirs = dirs[-1], dirs[:-1]
    if len(dirs) > 1:
        return None
    return (dirs[0] if dirs else "default"), split


def _license(card: dict) -> str | None:
    v = card.get("license")
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
    return str(v)[:100] if v else None


def _gated(card: dict) -> bool:
    g = card.get("gated")
    return g is True or (isinstance(g, str) and g.lower() not in ("", "false"))


def inspect_dataset(catalog: HubCatalog, repo: PinnedRepo, *, credential_approved: bool = False) -> DatasetInspection:
    card = catalog.card(repo)
    lic, gated = _license(card), _gated(card)
    if gated and not credential_approved:
        return DatasetInspection(
            "BLOCKED", license=lic, gated=True,
            reasons=("gated dataset: approved credential and terms required",),
            remediation=("accept the dataset terms on the Hub and supply an approved credential",),
        )
    groups: dict[tuple[str, str], list[str]] = {}
    script = False
    for pf in catalog.list_files(repo):
        if "/" not in pf.path and pf.path.endswith(".py"):
            script = True
            continue
        key = _classify(pf.path)
        if key:
            groups.setdefault(key, []).append(pf.path)
    if not groups:
        reasons = ("dataset provides only a loading script; remote scripts are never executed",) if script else (
            "no supported data files (parquet/jsonl/csv/tsv/txt) found",
        )
        return DatasetInspection("UNSUPPORTED", license=lic, gated=gated, reasons=reasons)
    configs: dict[str, list[str]] = {}
    for cfg, split in groups:
        configs.setdefault(cfg, []).append(split)
    return DatasetInspection(
        "SUPPORTED",
        configs={c: tuple(sorted(s)) for c, s in sorted(configs.items())},
        files={k: tuple(sorted(v)) for k, v in sorted(groups.items())},
        license=lic, gated=gated,
        warnings=("loading script ignored; data files used",) if script else (),
    )
