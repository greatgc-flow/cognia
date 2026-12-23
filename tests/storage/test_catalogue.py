"""Lane INDEX: unranked search opens only the sources the lexical catalogue routes to (wave 1240)."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from cognia.storage import publish
from tests.storage.test_publish import CTX, Lab, _claim_publish, inputs, lab, legacy_capture, lexical_lab  # noqa: F401
from tests.storage.test_publish_rank import publish_sources
from tests.storage.test_visibility_batch import hit_keys, publish_many, search


_NAME = "lexical-catalogue.sqlite"


def _catalogue_file(root: Path) -> Path:
    found, = root.rglob(_NAME)
    return found


def _drop_catalogue(root: Path) -> None:
    for path in root.rglob(_NAME):
        path.unlink()


def _members(root: Path) -> dict[str, tuple[str, int, int]]:
    with closing(sqlite3.connect(_catalogue_file(root))) as db:
        rows = db.execute("SELECT gen, lexical_hash, rows, legacy FROM catalogue_member").fetchall()
    return {gen: (digest, count, legacy) for gen, digest, count, legacy in rows}


def _lexical_opens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every SQLite open of a source's lexical file from now on."""
    real = sqlite3.connect
    opened: list[str] = []

    def connect(database, *args, **kwargs):
        target = str(database).partition("?")[0]
        if target.endswith("/" + publish._LEXICAL):
            opened.append(target)
        return real(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    return opened


def _one(revision: int) -> tuple[tuple[str, bytes], ...]:
    return ((f"u{revision}", b"needle\n"),)


def _add(lab: Lab, writer, revision: int, expected: str | None) -> str:
    """Publish source S<revision> on top of `expected` and return its generation key."""
    event, evidence = inputs(revision, source_id=f"S{revision}", parts=_one(revision))
    staged = writer.stage(CTX, event, evidence)
    lease = _claim_publish(lab.leases, event)
    assert writer.publish(CTX, event, evidence, expected=expected, lease=lease).swapped
    return staged.generation


def _writer(lab: Lab, count: int):
    revisions = range(1, count + 1)
    return lab.open(sources={r: f"S{r}" for r in revisions}, parts={r: _one(r) for r in revisions})


def _counted_search(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int):
    """Run one unranked search over `size` sources, two of which match, and record what it touches."""
    generations = publish_many(lab, size, hits={1, 2})
    reader = lab.open(trusted=False)
    unrouted = generations[2:]
    calls: dict[str, list] = {"opens": [], "acl": [], "handles": [], "unrouted": []}
    counting = [False]

    def watch(module, name: str, count: str | None = None) -> None:
        real = getattr(module, name)

        def wrapper(path, *args, **kwargs):
            if counting[0]:
                text = str(path)
                if count == "opens":
                    if text.partition("?")[0].endswith("/" + publish._LEXICAL):
                        calls[count].append(text)
                elif count is not None:
                    calls[count].append(text)
                if any(key in text for key in unrouted):
                    calls["unrouted"].append((name, text))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(module, name, wrapper)

    watch(os, "lstat")
    watch(os, "stat")
    watch(sqlite3, "connect", "opens")
    watch(publish, "_private", "acl")
    watch(publish, "_windows_handle", "handles")
    with reader.pin(CTX, generations[-1]) as token:
        counting[0] = True
        found = search(reader, token, "needle", "rank")
        counting[0] = False

    assert not found.stale and not found.missing and found.searched == size
    assert hit_keys(found) == sorted(generations[:2])
    return calls


@pytest.mark.parametrize("size", [3, 30])
def test_search_opens_constant(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    import cognia.storage.catalogue  # noqa: F401

    calls = _counted_search(lab, monkeypatch, size)

    assert calls["unrouted"] == []
    assert len(calls["opens"]) == 2, calls["opens"]
    # (d+3) folders and marker, w state files, 1 catalogue, 2 per opened source: 17 with d=6, w=3.
    parts = len(Path(os.path.abspath(lab.root)).parts)
    state = sum(Path(path).name.startswith(publish._STATE) for path in calls["acl"])
    assert len(calls["acl"]) == parts + 2 + state + 1 + 4, calls["acl"]


@pytest.mark.skipif(os.name != "nt", reason="handles are Windows CreateFile calls")
@pytest.mark.parametrize("size", [3, 30])
def test_search_handles(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    import cognia.storage.catalogue  # noqa: F401

    calls = _counted_search(lab, monkeypatch, size)

    # 2d+6+2(M+U)+2*confirmed with M=2, U=0, two hashed: 26 on the fixture (d=6).
    assert len(calls["handles"]) == 2 * len(Path(os.path.abspath(lab.root)).parts) + 12, calls["handles"]


# Source 2 matches neither query. "a1" is a unit ID in source 1 and a body word in source 3.
_ORDER_PARTS = {
    1: (("a1", b"needle alpha\n"), ("a2", b"filler\n"), ("a3", b"needle needle beta\n")),
    2: (("b1", b"filler only\n"),),
    3: (("c1", b"gamma a1 needle\n"), ("c2", b"needle\n")),
}


@pytest.mark.parametrize("query", ["needle", "a1"], ids=["fts", "exact"])
def test_index_order_equals_per_source(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, query: str) -> None:
    import cognia.storage.catalogue  # noqa: F401

    generations = publish_sources(lexical_lab, _ORDER_PARTS)
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)

    def run():
        opened.clear()
        with reader.pin(CTX, generations[-1]) as token:
            found = reader.search_pinned(CTX, token, query)
        # Exact mode shows only the literal hits, as `kb search --mode exact` does.
        hits = [item for item in found.hits if query != "a1" or item[1].unit_id == query]
        return hits, found.missing, found.stale, found.legacy, found.searched, found.partial

    indexed = run()
    assert len(opened) < len(generations), opened
    _drop_catalogue(lexical_lab.root)
    per_source = run()

    assert len(opened) == len(generations), opened
    assert indexed[0] and indexed == per_source


def test_catalogue_backfill_at_carry(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    import cognia.storage.catalogue  # noqa: F401

    writer = _writer(lexical_lab, 4)
    first = _add(lexical_lab, writer, 1, None)
    second = _add(lexical_lab, writer, 2, first)
    _drop_catalogue(lexical_lab.root)  # a store published before the catalogue existed
    third = _add(lexical_lab, writer, 3, second)

    keys = [first, second, third]
    with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as db:
        text, = db.execute("SELECT manifest FROM publication_generation WHERE generation = ?", (third,)).fetchone()
    manifest = json.loads(text)
    artifacts = manifest.pop("carried") | {third: manifest}
    assert _members(lexical_lab.root) == {key: (artifacts[key]["lexical_hash"], 1, 0) for key in keys}
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db:
        units = db.execute("SELECT gen, unit_id FROM catalogue_units").fetchall()
    assert sorted(units) == sorted((key, f"u{number}") for number, key in enumerate(keys, 1))

    touched: list[str] = []

    def watch(module, name: str) -> None:
        real = getattr(module, name)

        def wrapper(path, *args, **kwargs):
            if any(key in str(path) for key in keys):
                touched.append(str(path))
            return real(path, *args, **kwargs)

        monkeypatch.setattr(module, name, wrapper)

    watch(publish, "_file")
    watch(publish, "_windows_handle")
    watch(sqlite3, "connect")
    _add(lexical_lab, writer, 4, third)

    assert touched == []  # every carried member is catalogued, so none is hashed or opened


def test_catalogue_member_deleted_still_served(lexical_lab: Lab) -> None:
    import cognia.storage.catalogue  # noqa: F401

    generations = publish_many(lexical_lab, 3)
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        assert db.execute("DELETE FROM catalogue_member WHERE gen = ?", (generations[0],)).rowcount == 1
        db.execute("DELETE FROM catalogue_units WHERE gen = ?", (generations[0],))
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", "rank")

    assert not found.stale and not found.missing and found.searched == 3
    assert hit_keys(found) == sorted(generations)


def test_index_missing_falls_back(lexical_lab: Lab) -> None:
    generations = publish_many(lexical_lab, 3, hits={1, 2})
    reader = lexical_lab.open(trusted=False)

    def assert_served() -> None:
        with reader.pin(CTX, generations[-1]) as token:
            found = search(reader, token, "needle", "rank")
        assert not found.stale and not found.missing and found.searched == 3
        assert hit_keys(found) == sorted(generations[:2])

    unopenable = next(lexical_lab.root.rglob(_NAME), lexical_lab.root / publish._PROJECTIONS / _NAME)
    unopenable.write_bytes(b"not a database\n" * 100)
    assert_served()
    _drop_catalogue(lexical_lab.root)
    assert_served()


def test_legacy_member_uses_per_source_path(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    writer = _writer(lexical_lab, 2)
    with legacy_capture(monkeypatch):
        old = _add(lexical_lab, writer, 1, None)
    new = _add(lexical_lab, writer, 2, old)
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)

    with reader.pin(CTX, new) as token:
        found = search(reader, token, "needle", "rank")
    assert not found.stale and not found.missing and found.searched == 2
    assert hit_keys(found) == sorted([old, new])
    assert [ref["id"] for ref in found.legacy] == ["S1"]

    opened.clear()
    with reader.pin(CTX, new) as token:
        found = search(reader, token, "absent", "rank")
    # A legacy member has no catalogue rows, so it is opened whatever the query.
    assert any(old in path for path in opened), opened
    assert [ref["id"] for ref in found.legacy] == ["S1"] and found.searched == 2
