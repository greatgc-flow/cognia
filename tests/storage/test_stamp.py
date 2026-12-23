"""Lane STAMP: search stat-checks every visible source and hashes only the files it serves (wave 1240)."""

import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import publish
from tests.storage.test_publish import CTX, Lab, lab, lexical_lab  # noqa: F401
from tests.storage.test_publish_rank import publish_sources
from tests.storage.test_visibility_batch import hit_keys, publish_many, search


def _lexical(root: Path, key: str) -> Path:
    return root / publish._PROJECTIONS / key / publish._LEXICAL


def _rewrite(path: Path, change: Callable[[bytearray], None]) -> None:
    """Change a published file in place and keep its size and mtime, so its stat stamp still matches."""
    before = path.stat()
    data = bytearray(path.read_bytes())
    change(data)
    with path.open("r+b") as stream:
        stream.write(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)


def _flip(data: bytearray) -> None:
    data[99] ^= 1  # the writer's SQLite version number: no query reads it, only a hash sees it


def _missing(found) -> list[str]:
    return [ref["id"] for ref in found.missing]


@pytest.mark.parametrize("size", [3, 30])
def test_search_hashes_no_unserved_file(lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int) -> None:
    generations = publish_many(lab, size, hits={1, 2})
    reader = lab.open(trusted=False)
    real_file, real_digest = publish._file, publish.file_digest
    files: list[Path] = []
    digests: list[str] = []

    def file(path, **kwargs):
        if (lab.root / publish._PROJECTIONS) in Path(path).parents:  # not the root marker
            files.append(path)
        return real_file(path, **kwargs)

    def digest(stream, name):
        digests.append(name)
        return real_digest(stream, name)

    monkeypatch.setattr(publish, "_file", file)
    monkeypatch.setattr(publish, "file_digest", digest)
    for path in ("rank", "ranked"):
        with reader.pin(CTX, generations[-1]) as token:
            files.clear()
            digests.clear()
            found = search(reader, token, "needle", path)
        assert not found.stale and found.searched == size and not found.missing
        assert hit_keys(found) == sorted(generations[:2])
        assert (len(files), len(digests)) == (0, 2), f"{path}: _file {len(files)}, file_digest {len(digests)}"


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_page_source_bitflip_dropped(lexical_lab: Lab, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    damaged = _lexical(lexical_lab.root, generations[0])
    _rewrite(damaged, _flip)
    with closing(sqlite3.connect(damaged)) as db:
        assert db.execute("SELECT count(*) FROM lexical_units").fetchone() == (1,)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale
    assert hit_keys(found) == sorted(generations[1:])
    assert _missing(found) == ["S1"]


def test_lookup_pinned_confirms_all(lexical_lab: Lab) -> None:
    generations = publish_many(lexical_lab, 12)
    # The eleventh source is past any first page of ten.
    _rewrite(_lexical(lexical_lab.root, generations[-2]), _flip)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.lookup_pinned(CTX, token, "needle")

    assert sorted(key for key, _ in found) == sorted([*generations[:-2], generations[-1]])


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_select_hashes_only_the_selected_page(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    reader = lexical_lab.open(trusted=False)
    rank = None if path == "rank" else publish.Ranking(10)
    real = publish.file_digest
    digests: list[str] = []

    def digest(stream, name):
        digests.append(name)
        return real(stream, name)

    def first(hits):
        return list(hits)[:1]

    monkeypatch.setattr(publish, "file_digest", digest)
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, "needle", rank=rank, select=first)
    assert len(found.hits) == 3 and len(digests) == 1

    # A damaged selected source is dropped, and the one that takes its place is hashed too.
    served = found.hits[0][0]
    _rewrite(_lexical(lexical_lab.root, served), _flip)
    digests.clear()
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, "needle", rank=rank, select=first)
    assert not found.stale and found.searched == 2 and len(found.missing) == 1
    assert hit_keys(found) == sorted(key for key in generations if key != served)
    assert len(digests) == 2


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_old_manifest_without_stat_still_served(lexical_lab: Lab, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as conn, conn:
        where = (CTX.namespace, generations[-1])
        (text,) = conn.execute(
            "SELECT manifest FROM publication_generation WHERE namespace = ? AND generation = ?", where).fetchone()
        manifest = json.loads(text)
        for artifact in (manifest, *manifest["carried"].values()):
            del artifact["lexical_stat"]
        conn.execute("UPDATE publication_generation SET manifest = ? WHERE namespace = ? AND generation = ?",
                     (json.dumps(manifest), *where))
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)
    assert not found.stale and not found.missing
    assert hit_keys(found) == sorted(generations)

    # Without a stamp the whole file is hashed, so damage is still caught.
    _rewrite(_lexical(lexical_lab.root, generations[0]), _flip)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)
    assert hit_keys(found) == sorted(generations[1:])
    assert _missing(found) == ["S1"]


def _not_a_database(data: bytearray) -> None:
    data[:] = b"x" * len(data)


def _broken_pages(data: bytearray) -> None:
    page = int.from_bytes(data[16:18], "big")
    page = 65536 if page == 1 else page
    assert len(data) > page
    data[page:] = b"\xff" * (len(data) - page)  # the schema page stays readable


def test_damage_first_met_in_the_partial_tier_drops_only_that_source(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    generations = publish_many(lexical_lab, 12, hits={1, 2, 3})
    _rewrite(_lexical(lexical_lab.root, generations[0]), _flip)  # the scan reads it without error
    real = LexicalIndex.part_counts

    def part_counts(index, generation, parts):
        if generation == generations[0]:
            raise sqlite3.DatabaseError("database disk image is malformed")
        return real(index, generation, parts)

    monkeypatch.setattr(LexicalIndex, "part_counts", part_counts)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle absent", "ranked")

    assert not found.stale
    assert _missing(found) == ["S1"] and found.searched == 11
    assert hit_keys(found) == sorted(generations[1:3]) and found.partial == 2


def test_damaged_source_that_fills_the_page_gives_way_to_partial_matches(lexical_lab: Lab) -> None:
    generations = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha gamma\n"), ("s1b", b"alpha gamma two\n")),
        2: (("s2a", b"alpha five\n"), ("s2b", b"filler one\n"), ("s2c", b"filler two\n"), ("s2d", b"filler three\n")),
    })
    _rewrite(_lexical(lexical_lab.root, generations[0]), _flip)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, "alpha gamma", rank=publish.Ranking(2))

    assert not found.stale and _missing(found) == ["S1"]
    assert [hit.unit_id for _, hit, _ in found.hits] == ["s2a"] and found.partial == 1


def _drop_start_byte(data: bytearray) -> None:
    assert b'"start_byte"' in data
    data[:] = data.replace(b'"start_byte"', b'"start_bytX"')


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_anchor_without_start_byte_drops_only_that_source(lexical_lab: Lab, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    _rewrite(_lexical(lexical_lab.root, generations[0]), _drop_start_byte)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale and _missing(found) == ["S1"]
    assert hit_keys(found) == sorted(generations[1:])


def _taken_away(path: Path) -> None:
    path.unlink()


def _replaced_by_a_folder(path: Path) -> None:
    path.unlink()
    path.mkdir()


@pytest.mark.parametrize("path", ["rank", "ranked"])
@pytest.mark.parametrize("change", [_taken_away, _replaced_by_a_folder])
def test_deleted_or_non_plain_lexical_file_drops_only_that_source(lexical_lab: Lab, change, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    change(_lexical(lexical_lab.root, generations[0]))
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale and _missing(found) == ["S1"]
    assert hit_keys(found) == sorted(generations[1:])


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_revocation_after_confirmation_never_serves_an_unhashed_hit(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str,
) -> None:
    generations = publish_many(lexical_lab, 3)
    reader = lexical_lab.open(trusted=False)
    real_hash, visible = publish._hash_served, reader._visible
    hashed: list[str] = []
    revoked: set[str] = set()

    def hash_served(file, digest):
        hashed.append(file.parent.name)
        revoked.add(f"S{generations.index(file.parent.name) + 1}")
        return real_hash(file, digest)

    monkeypatch.setattr(publish, "_hash_served", hash_served)
    monkeypatch.setattr(reader, "_visible", lambda ctx, refs: tuple(
        ref for ref in visible(ctx, refs) if ref["id"] not in revoked))
    rank = None if path == "rank" else publish.Ranking(10)
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, "needle", rank=rank, select=lambda hits: list(hits)[:1])

    assert hashed and (found.stale or {key for key, _, _ in found.hits[:1]} <= set(hashed))


@pytest.mark.parametrize("query", ["needle", "needle absent"])
def test_changed_mtime_with_intact_bytes_is_hashed_once_and_served(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, query: str,
) -> None:
    generations = publish_many(lexical_lab, 12, hits={1, 2, 3})
    touched = _lexical(lexical_lab.root, generations[0])
    info = touched.stat()
    os.utime(touched, ns=(info.st_atime_ns, info.st_mtime_ns - 10**9))
    reader = lexical_lab.open(trusted=False)
    real = publish.file_digest
    digests: list[str] = []

    def digest(stream, name):
        digests.append(name)
        return real(stream, name)

    monkeypatch.setattr(publish, "file_digest", digest)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, query, "ranked")

    assert not found.stale and not found.missing
    assert hit_keys(found) == sorted(generations[:3])
    assert len(digests) == 3


@pytest.mark.parametrize("path", ["rank", "ranked"])
@pytest.mark.parametrize("change", [_not_a_database, _broken_pages])
def test_malformed_lexical_marked_missing(lexical_lab: Lab, change, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    _rewrite(_lexical(lexical_lab.root, generations[0]), change)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale
    assert hit_keys(found) == sorted(generations[1:])
    assert _missing(found) == ["S1"]
