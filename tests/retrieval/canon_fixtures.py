"""Public fixture builder for the external canon snapshot (invented text only).

Plays the canon exporter and the canon operator in tests.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

COMMIT1 = "a" * 40
COMMIT2 = "b" * 40

TEST_RULES: dict[str, Any] = {
    "rules_version": "test-1",
    "source_id": "(?<![A-Za-z0-9:>])demo-[a-z]+",
    "rules": [
        {"prefix": "section-", "marker": "<<section-(\\d+)>>$"},
        {"prefix": "x-", "marker": "-- box (\\d+) --$"},
    ],
}

# Wave 1236 entries; tests add them in their own snapshot, not in standard_entries().
STEPS_TEXT = "<<section-1>>\na\n<<section-2>>\nb\n<<section-4>>\nc\n"
MIXED_TEXT = "<<section-1>>\n<<section-3>>\n<<section-2>>\n"

ALPHA_TEXT = "첫 줄 예시\r\nsecond line\n셋째"
BETA_TEXT = (
    "intro line\n<<section-1>>\nalpha body\n<<section-2>>\n"
    "beta body one\nbeta body two\n-- box 7 --\nbox body\n"
)
GAMMA_TEXT = "<<section-3>>\na\n<<section-3>>\nb\n"
DELTA_TEXT = "a\n```\nb\n"

Record = dict[str, Any] | str
Mutate = Callable[[dict[str, Any], list[Record]], None]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def entry(
    id_: str, text: str, *, path: str | None = None, role: str = "content"
) -> dict[str, Any]:
    return {
        "record": "entry",
        "id": id_,
        "path": path if path is not None else f"notes/{id_}.md",
        "role": role,
        "sha256": sha(text.encode("utf-8")),
        "text": text,
    }


def standard_entries() -> list[dict[str, Any]]:
    return [
        entry("demo-alpha", ALPHA_TEXT, path="notes/alpha.md"),
        entry("demo-beta", BETA_TEXT, path="notes/beta.md"),
        entry("demo-gamma", GAMMA_TEXT, path="notes/gamma.md"),
        entry("demo-delta", DELTA_TEXT, path="notes/delta.md"),
    ]


def _dump(obj: Record) -> str:
    if isinstance(obj, str):
        return obj
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_export(
    dir: Path,
    entries: Iterable[dict[str, Any]],
    withheld: Iterable[str],
    *,
    schema: str = "1.0",
    commit: str = COMMIT1,
    synthetic: bool = True,
    withheld_documents: int = 0,
    mutate: Mutate | None = None,
) -> Path:
    """Write a valid export file; `mutate(header, records)` may break it first.

    Records may be replaced by raw line strings. Digests are computed after
    `mutate`, so only the mutation itself is invalid.
    """
    dir.mkdir(parents=True, exist_ok=True)
    header: dict[str, Any] = {
        "record": "header",
        "schema": schema,
        "snapshot": commit,
        "synthetic": synthetic,
        "withheld_documents": withheld_documents,
    }
    records: list[Record] = [dict(e) for e in entries]
    records += [{"record": "withheld", "id": w} for w in withheld]
    if mutate is not None:
        mutate(header, records)
    body = "".join(_dump(r) + "\n" for r in records).encode("utf-8")
    header["record_count"] = len(records)
    header["body_sha256"] = sha(body)
    path = dir / "export.jsonl"
    path.write_bytes(_dump(header).encode("utf-8") + b"\n" + body)
    return path


def rewrite_digest(path: Path) -> None:
    """Recompute `body_sha256` after the test changed body bytes."""
    data = path.read_bytes()
    i = data.index(b"\n")
    header = json.loads(data[:i])
    body = data[i + 1 :]
    header["body_sha256"] = sha(body)
    path.write_bytes(_dump(header).encode("utf-8") + b"\n" + body)


def write_allowlist(
    dir: Path, ids: Iterable[str], *, commit: str = COMMIT1, recipient: str = "any"
) -> Path:
    dir.mkdir(parents=True, exist_ok=True)
    path = dir / "allowlist.json"
    data = {
        "allowlist_version": "al-1",
        "commit": commit,
        "recipient": recipient,
        "ids": list(ids),
    }
    path.write_text(json.dumps(data), encoding="utf-8", newline="\n")
    return path


def write_rules(dir: Path, rules: Mapping[str, Any] = TEST_RULES) -> Path:
    dir.mkdir(parents=True, exist_ok=True)
    path = dir / "locators.json"
    path.write_text(json.dumps(rules), encoding="utf-8", newline="\n")
    return path


def fake_canon_tree(root: Path) -> tuple[Path, Path]:
    """Create `canon/` (invented .md files and .git/HEAD) and `export/`."""
    canon = root / "canon"
    (canon / ".git").mkdir(parents=True)
    (canon / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (canon / "notes").mkdir()
    (canon / "notes" / "alpha.md").write_text("invented alpha\n", encoding="utf-8")
    (canon / "notes" / "beta.md").write_text("invented beta\n", encoding="utf-8")
    export = root / "export"
    export.mkdir()
    return canon, export


def fingerprint(root: Path) -> dict[str, tuple[int, int, str]]:
    """Every file -> (size, mtime_ns, sha256); directories as `d:<rel>` entries."""
    out: dict[str, tuple[int, int, str]] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            out["d:" + rel] = (0, 0, "dir")
        else:
            st = p.stat()
            out[rel] = (st.st_size, st.st_mtime_ns, sha(p.read_bytes()))
    return out
