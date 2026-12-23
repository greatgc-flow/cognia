"""Lane INDEX: unranked search opens only the sources the lexical catalogue routes to (wave 1240)."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import catalogue, publish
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


# Source 2 matches no query. "a1" is a unit ID in source 1 and a body word in source 3.
_ORDER_PARTS = {
    1: (("a1", b"needle alpha\n"), ("a2", b"filler\n"), ("a3", b"needle needle beta\n"),
        ("a4", "검토 보고서를 확인했다\n".encode()), ("a5", b"API-Server restarted\n")),
    2: (("b1", b"filler only\n"),),
    3: (("c1", b"gamma a1 needle\n"), ("c2", b"needle\n"), ("c3", "검토보고 완료\n".encode()),
        ("c4", "apiserver 점검\n".encode())),
}
_ORDER_QUERIES = {
    "fts": "needle", "exact": "a1", "mixed-case": "NeEdLe", "punctuation": "needle, alpha!",
    "upper-unit-id": "A1", "word-unit-id": "c3", "korean-particle": "보고서를", "korean-spaced": "검토 보고",
    "korean-compact": "검토보고", "one-char": "검", "two-chars": "검토", "hyphenated": "API-Server",
    "compact-latin": "apiserver",
}


@pytest.mark.parametrize("query", list(_ORDER_QUERIES.values()), ids=list(_ORDER_QUERIES))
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


@pytest.mark.parametrize("fault", ["needs-rebuild", "no-lexical-hash"])
def test_bad_carried_member_does_not_stop_publication(
        lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    writer = _writer(lexical_lab, 3)
    first = _add(lexical_lab, writer, 1, None)
    second = _add(lexical_lab, writer, 2, first)
    _drop_catalogue(lexical_lab.root)
    real_add, real_carry = catalogue.add, publish.Publisher._carry

    def add(db, gen, *args):
        if gen == first:
            raise RuntimeError("rebuild required: re-ingest from source")
        real_add(db, gen, *args)

    def carry(*args):
        carried = real_carry(*args)
        del carried[first]["lexical_hash"]
        return carried

    if fault == "needs-rebuild":
        monkeypatch.setattr(catalogue, "add", add)
    else:
        monkeypatch.setattr(publish.Publisher, "_carry", carry)

    third = _add(lexical_lab, writer, 3, second)

    assert set(_members(lexical_lab.root)) == {second, third}


def test_catalogue_runtime_error_falls_back(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    generations = publish_many(lexical_lab, 3, hits={1, 2})

    def refuse(*args):
        raise RuntimeError("rebuild required: re-ingest from source")

    monkeypatch.setattr(catalogue, "unrouted", refuse)
    monkeypatch.setattr(catalogue, "incomplete", refuse)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", "rank")

    assert not found.stale and not found.missing and found.searched == 3
    assert hit_keys(found) == sorted(generations[:2])
    assert publish._drifted(lexical_lab.root, {generations[0]: "0" * 64}) == {generations[0]}


def test_unit_without_word_row_is_copied() -> None:
    """The member row counts every unit of the file, and an exact unit id still routes to it."""
    with closing(sqlite3.connect(":memory:")) as source, closing(sqlite3.connect(":memory:")) as db:
        LexicalIndex(source)
        source.executemany("INSERT INTO lexical_units (row_id, generation, unit_id, anchor) VALUES (?, 'g', ?, '{}')",
                           [(1, "u1"), (2, "u2")])
        source.execute("INSERT INTO lexical_fts (rowid, body, compact, grams, cgrams) VALUES (1, 'needle', '', '', '')")
        catalogue.initialize(db)
        catalogue.add(db, "g", "h", source)

        assert catalogue.members(db, ["g"]) == {"g": ("h", 2, 0)}
        assert catalogue.incomplete(db, {"g": "h"}) == set()
        assert catalogue.unrouted(db, {"g": "h"}, "u2") == set()


def test_busy_catalogue_is_not_replaced(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    writer = _writer(lexical_lab, 2)
    first = _add(lexical_lab, writer, 1, None)
    real, unlinked = Path.unlink, []

    def unlink(path: Path, *args, **kwargs) -> None:
        unlinked.append(path.name)
        real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root), isolation_level=None)) as db:
        db.execute("BEGIN EXCLUSIVE")
        _add(lexical_lab, writer, 2, first)
        db.execute("ROLLBACK")

    assert _NAME not in unlinked  # Windows refuses to remove an open file, which would hide the attempt
    assert set(_members(lexical_lab.root)) == {first}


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
