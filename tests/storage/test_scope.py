"""Lane SCOPE: one search qualifies and holds the shared folder chain once (wave 1240)."""

import ctypes
import json
import os
import sqlite3
from collections import Counter
from contextlib import closing, nullcontext
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import pytest

from cognia.contracts.ports import NotFound
from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import catalogue, publish
from cognia.storage.migrations import MIGRATIONS, migrate
from tests.storage.test_publish import CTX, Lab, inputs, lab  # noqa: F401
from tests.storage.test_visibility_batch import hit_keys, publish_many, search

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows handle chain")


def _depth(root: Path) -> int:
    return len(Path(os.path.abspath(root)).parts) - 1


def _movable(path: Path) -> bool:
    """Rename `path` and put it straight back; False when Windows refuses."""
    aside = path.with_name(path.name + ".aside")
    try:
        os.rename(path, aside)
    except PermissionError:
        return False
    os.rename(aside, path)
    return True


@pytest.mark.parametrize("size", [3, 30])
def test_search_qualifies_shared_folders_once(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    generations = publish_many(lab, size, hits={1, 2})
    reader = lab.open(trusted=False)
    root = lab.root
    state = root / publish._STATE
    projections = root / publish._PROJECTIONS
    shared = [root, *root.parents, root / publish._MARKER, projections,
              state, state.with_name(state.name + "-wal"), state.with_name(state.name + "-shm")]

    def files(keys):
        return [path for key in keys for path in (projections / key, projections / key / publish._LEXICAL)]

    # The catalogue answers "rank": only the two sources with a hit are opened, whatever the size.
    expected = {"rank": [*shared, projections / catalogue.NAME, *files(generations[:2])],
                "ranked": [*shared, *files(generations)]}
    totals = {"rank": _depth(root) + 3 + 3 + 1 + 2 * 2, "ranked": _depth(root) + 3 + 3 + 2 * size}
    real_private, real_staged = publish._private, reader._staged
    qualified: list[Path] = []
    staged: list[str] = []

    def private(path, **kwargs):
        qualified.append(Path(path))
        return real_private(path, **kwargs)

    def staging(where, key, **kwargs):
        staged.append(key)
        return real_staged(where, key, **kwargs)

    monkeypatch.setattr(publish, "_private", private)
    monkeypatch.setattr(reader, "_staged", staging)
    # A second connection keeps the -wal and -shm sidecars in place for the whole search.
    with closing(sqlite3.connect(state, isolation_level=None)) as keeper:
        keeper.execute("SELECT count(*) FROM sqlite_schema").fetchall()
        # The two-part query matches nothing in full, so the partial tier reopens every source.
        for query, path in (("needle", "rank"), ("needle", "ranked"), ("needle absent", "ranked")):
            once, total = expected[path], totals[path]
            with reader.pin(CTX, generations[-1]) as token:
                assert all(item.exists() for item in once)
                qualified.clear()
                staged.clear()
                found = search(reader, token, query, path)
            assert not found.stale and found.searched == size
            if query == "needle":
                assert hit_keys(found) == sorted(generations[:2])
            else:
                assert len(staged) > size, "the partial tier did not reopen any source"
            assert len(qualified) == total, f"{query!r}/{path}: {len(qualified)} ACL reads, expected {total}"
            assert Counter(qualified) == Counter(once)


@windows_only
@pytest.mark.parametrize("size", [3, 30])
def test_search_handles(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    generations = publish_many(lab, size, hits={1, 2})
    reader = lab.open(trusted=False)
    shared = 2 * _depth(lab.root) + 5
    # "rank" opens the catalogue, then four handles per confirmed source; "ranked" two per source, two more if confirmed.
    totals = {"rank": shared + 1 + 4 * 2, "ranked": shared + 2 * size + 2 * 2}
    real = publish._windows_handle
    opened: list[Path] = []

    def counting(path, **kwargs):
        opened.append(path)
        return real(path, **kwargs)

    monkeypatch.setattr(publish, "_windows_handle", counting)
    for path in ("rank", "ranked"):
        with reader.pin(CTX, generations[-1]) as token:
            opened.clear()
            found = search(reader, token, "needle", path)
        assert not found.stale and found.searched == size
        assert len(opened) == totals[path], f"{path}: {len(opened)} handles, expected {totals[path]}"


@windows_only
def test_handle_builds_no_dll_after_warmup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with publish._windows_handle(tmp_path, directory=True):
        pass
    real = ctypes.WinDLL
    built: list[str] = []

    def counting(name, *args, **kwargs):
        built.append(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(ctypes, "WinDLL", counting)
    for _ in range(100):
        with publish._windows_handle(tmp_path, directory=True):
            pass
    assert len(built) == 0, f"{len(built)} DLL objects built by 100 opens"


@windows_only
def test_scope_holds_ancestors(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    generations = publish_many(lab, 3)
    reader = lab.open(trusted=False)
    projections = lab.root / publish._PROJECTIONS
    real = reader._staged
    renamed: list[list[str]] = []

    def staging(root, key, **kwargs):
        # An open handle below a folder blocks its rename. `projections` has one only
        # once the first source's folder is held, so it is probed from the second call.
        held = [lab.root, projections] if renamed else [lab.root]
        renamed.append([path.name for path in held if _movable(path)])
        return real(root, key, **kwargs)

    monkeypatch.setattr(reader, "_staged", staging)
    for path in ("rank", "ranked"):
        renamed.clear()
        with reader.pin(CTX, generations[-1]) as token:
            found = search(reader, token, "needle", path)
        assert not found.stale and found.searched == 3
        assert renamed == [[], [], []], f"{path}: folders renamed mid-search: {renamed}"
        # Nothing stays held once the search has returned.
        assert _movable(projections) and _movable(lab.root)


@windows_only
def test_scope_locks_folders_with_nothing_open_below(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    generations = publish_many(lab, 3)
    reader = lab.open(trusted=False)
    projections = lab.root / publish._PROJECTIONS
    real = reader._staged
    renamed: list[str] = []
    probed: list[Path] = []

    def staging(root, key, **kwargs):
        if not probed and _movable(projections):  # no source folder is held yet
            renamed.append(projections.name)
        staged = real(root, key, **kwargs)
        probed.append(staged.lexical_path.parent)
        if _movable(probed[-1]):  # held, with no file open in it
            renamed.append(probed[-1].name)
        return staged

    monkeypatch.setattr(reader, "_staged", staging)
    for path in ("rank", "ranked"):
        renamed.clear()
        probed.clear()
        with reader.pin(CTX, generations[-1]) as token:
            assert search(reader, token, "needle", path).searched == 3
        assert len(probed) == 3 and renamed == [], f"{path}: folders renamed mid-search: {renamed}"
        assert all(_movable(folder) for folder in (projections, *probed))


@windows_only
def test_scope_lets_writers_replace_files_in_held_folders(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    generations = publish_many(lab, 3)
    reader = lab.open(trusted=False)
    real = reader._staged
    replaced: list[Path] = []

    def staging(root, key, **kwargs):
        staged = real(root, key, **kwargs)
        for folder in (lab.root, lab.root / publish._PROJECTIONS, staged.lexical_path.parent):
            source, target = folder / "scope-probe.tmp", folder / "scope-probe"
            source.write_bytes(b"x")
            source.replace(target)  # an atomic publish by another writer
            target.unlink()
            replaced.append(target)
        return staged

    monkeypatch.setattr(reader, "_staged", staging)
    with reader.pin(CTX, generations[-1]) as token:
        assert search(reader, token, "needle", "rank").searched == 3
    assert len(replaced) == 9


@windows_only
def test_scope_refuses_reparse_child(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    from _winapi import CreateJunction

    generations = publish_many(lab, 3)
    reader = lab.open(trusted=False)
    directory = lab.root / publish._PROJECTIONS / generations[1]
    outside = lab.root.parent / "outside"
    real_staged = reader._staged
    touched: list[Path] = []

    def staging(root, key, **kwargs):
        if key == generations[1] and not outside.exists():
            directory.rename(outside)
            CreateJunction(str(outside), str(directory))
        return real_staged(root, key, **kwargs)

    def watched(real):
        def call(path, *args, **kwargs):
            if directory in Path(path).parents:
                touched.append(Path(path))
            return real(path, *args, **kwargs)
        return call

    monkeypatch.setattr(reader, "_staged", staging)
    for name in ("_windows_handle", "_private", "_connect"):
        monkeypatch.setattr(publish, name, watched(getattr(publish, name)))
    for path in ("rank", "ranked"):
        with reader.pin(CTX, generations[-1]) as token:
            touched.clear()
            try:
                found = search(reader, token, "needle", path)
            finally:
                if outside.exists():
                    directory.rmdir()  # removes the junction, not its target
                    outside.rename(directory)
        assert not found.stale and found.searched == 2
        assert [ref["id"] for ref in found.missing] == ["S2"]
        assert hit_keys(found) == sorted([generations[0], generations[2]])
        assert touched == [], f"{path}: read through the junction: {touched}"


def test_scope_memo_is_per_call(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    generations = publish_many(lab, 3)
    reader = lab.open(trusted=False)
    real = publish._private
    refused: set[Path] = set()
    monkeypatch.setattr(publish, "_private",
                        lambda path, **kwargs: False if path in refused else real(path, **kwargs))
    for path in ("rank", "ranked"):
        with reader.pin(CTX, generations[-1]) as token:
            assert search(reader, token, "needle", path).searched == 3
            refused.add(lab.root)
            with pytest.raises(NotFound):
                search(reader, token, "needle", path)
            refused.clear()
            assert search(reader, token, "needle", path).searched == 3


def test_scope_lazy_with_patched_openers(monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = Lab(Path("."), Mock()).open()
    generation = sha256(b"evidence").hexdigest()
    _, evidence = inputs(1)
    files = {**evidence.files, publish._LEXICAL: b"synthetic lexical index"}
    digest = sha256(files[publish._LEXICAL]).hexdigest()
    manifest = json.dumps({
        "source": evidence.batch.source, "lexical_hash": digest, "verified_lexical_hash": digest,
        "files": {name: [value, len(evidence.files[name])] for name, value in evidence.hashes.items()},
    })
    opened: list[str] = []

    def refuse(path, **kwargs):
        opened.append(str(path))
        raise AssertionError("a patched search must not open or qualify a real path")

    with closing(sqlite3.connect(":memory:")) as db, closing(sqlite3.connect(":memory:")) as lexical:
        migrate(db, MIGRATIONS)
        db.execute("INSERT INTO evidence_generation VALUES (?, ?, 1, 7, 1, 1, ?)",
                   (CTX.namespace, generation, manifest))
        LexicalIndex(lexical).stage(generation, evidence.batch, evidence.raw, evidence.unit_ids)
        monkeypatch.setattr(publisher, "current", lambda ctx, *, view="canonical": generation)
        monkeypatch.setattr(publisher, "_root", lambda ctx: Path("."))
        monkeypatch.setattr(publisher, "_staged",
                            lambda root, key: publish.StagedGeneration(generation, Path(publish._LEXICAL)))
        monkeypatch.setattr(publish, "_file", lambda path, *, writable: BytesIO(files[path.name]))
        monkeypatch.setattr(publish, "_connect", lambda path, **kwargs: nullcontext(
            lexical if path.name == publish._LEXICAL else db))
        monkeypatch.setattr(publish, "_windows_handle", refuse)
        monkeypatch.setattr(publish, "_private", refuse)
        with publisher.pin(CTX, generation, view="evidence") as token:
            assert publisher.lookup_pinned(CTX, token, "revision")
            ranked = publisher.search_pinned(CTX, token, "revision", rank=publish.Ranking(10))
            assert ranked.hits and ranked.searched == 1
    assert opened == []
