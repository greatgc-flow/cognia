"""Ranked catalogue routing and partial-tier statistics (wave 1240)."""

import errno
import json
import os
import re
import sqlite3
import stat
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from cognia.contracts.ports import NotFound
from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import catalogue, publish
from tests.storage.test_catalogue import _catalogue_file, _drop_catalogue, _lexical_opens
from tests.storage.test_publish import CTX, Lab, _claim_publish, inputs, lexical_lab  # noqa: F401
from tests.storage.test_publish_rank import PARTIAL_PARTS, publish_sources
from tests.storage.test_stamp import _flip, _rewrite


_NO_MATCH = (("s3a", b"unrelated one\n"), ("s3b", b"unrelated two\n"), ("s3c", b"unrelated three\n"))


def _catalogue_opens(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every SQLite open of the lexical catalogue file from now on."""
    real = sqlite3.connect
    opened: list[str] = []

    def connect(database, *args, **kwargs):
        target = str(database).partition("?")[0]
        if target.endswith("/lexical-catalogue.sqlite"):
            opened.append(target)
        return real(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", connect)
    return opened


@pytest.mark.parametrize("paged", [False, True], ids=["all", "paged"])
@pytest.mark.parametrize(("query", "units", "partial"), [
    ("alpha", {"s1a", "s4a", "s5a"}, 0),
    ("alpha gamma", {"s1a", "s2a", "s4a", "s5a"}, 2),
    ("s1a", {"s1a"}, 0),
    ("alpha 밤", {"s1a", "s2a", "s4a", "s5a"}, 2),
    ("alpha 바다", {"s1a", "s2a", "s4a", "s5a"}, 2),
    ("alpha 무지개", {"s1a", "s2a", "s4a", "s5a"}, 2),
    ("alpha gamma 무지개", {"s1a", "s2a", "s4a", "s5a"}, 2),
    ("absenttoken", set(), 0),
])
def test_index_ranked_equals_per_source(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, paged: bool, query: str, units: set[str], partial: int,
) -> None:
    """R11a ranked preserves the complete lookup while skipping a no-match source (and unselected hits when paged)."""
    generations = publish_sources(lexical_lab, {
        **PARTIAL_PARTS,
        2: (("s2a", "gamma five 밤 바다 무지개\n".encode()), PARTIAL_PARTS[2][1]),
        3: (*_NO_MATCH, ("s3d", b"unrelated four\n"), ("s3e", b"unrelated five\n")),
        4: (("s4a", "alpha gamma 밤 바다 무지개\n".encode()),),
        5: (("s5a", "alpha gamma 밤 바다 무지개\n".encode()),),  # tie with s4a
    })
    reader = lexical_lab.open(trusted=False)
    cat_opened = _catalogue_opens(monkeypatch)
    opened = _lexical_opens(monkeypatch)
    real_weights = publish.weights
    observed: list[tuple[int, tuple[int, ...]]] = []

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return real_weights(n, dfs)

    monkeypatch.setattr(publish, "weights", record_weights)
    rank = publish.Ranking(10)
    select = (lambda hits: hits[:2]) if paged else None

    with reader.pin(CTX, generations[-1]) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        indexed_keys = {target.split("/")[-2] for target in opened}
        indexed_weights = list(observed)
        assert cat_opened, "catalogue read did not run"
        opened.clear()
        observed.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        per_source_weights = list(observed)

    assert indexed == per_source
    assert indexed_weights == per_source_weights
    assert not indexed.stale and not indexed.missing and not indexed.legacy
    assert indexed.searched == len(generations)
    assert {hit.unit_id for _, hit, _ in indexed.hits} == units
    assert indexed.partial == partial
    assert {target.split("/")[-2] for target in opened} == set(generations)
    if paged:
        assert indexed_keys == {key for key, _, _ in indexed.hits[:2]}
    else:
        assert indexed_keys == {key for key, _, _ in indexed.hits}


@pytest.mark.parametrize("paged", [False, True], ids=["all", "paged"])
def test_index_ranked_finds_source_holding_only_the_last_part(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, paged: bool,
) -> None:
    """R11a ranked keeps a source whose only match is the last query part, with per-source weights."""
    generations = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH, 4: (("s4a", "돌고래\n".encode()),)})
    reader = lexical_lab.open(trusted=False)
    cat_opened = _catalogue_opens(monkeypatch)
    real_weights = publish.weights
    observed: list[tuple[int, tuple[int, ...]]] = []

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return real_weights(n, dfs)

    monkeypatch.setattr(publish, "weights", record_weights)
    rank = publish.Ranking(10)
    select = (lambda hits: hits[:5]) if paged else None
    with reader.pin(CTX, generations[-1]) as token:
        indexed = reader.search_pinned(CTX, token, "alpha gamma 돌고래", rank=rank, select=select)
        indexed_weights = list(observed)
        assert cat_opened, "catalogue read did not run"
        observed.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha gamma 돌고래", rank=rank, select=select)
        per_source_weights = list(observed)

    assert indexed == per_source
    assert indexed_weights == per_source_weights
    assert "s4a" in {hit.unit_id for _, hit, _ in indexed.hits}


@pytest.mark.parametrize("paged", [False, True], ids=["all", "paged"])
@pytest.mark.parametrize("damage", ["deleted", "truncated"])
def test_index_ranked_reports_missing_nonmatch(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, paged: bool, damage: str,
) -> None:
    """R11a ranked excludes a deleted or damaged lexical file from the report and partial-tier weights."""
    _, _, nonmatch = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    lexical = lexical_lab.root / publish._PROJECTIONS / nonmatch / publish._LEXICAL
    if damage == "deleted":
        lexical.unlink()
    else:
        os.truncate(lexical, lexical.stat().st_size // 2)
    cat_opened = _catalogue_opens(monkeypatch)
    weights = publish.weights
    observed: list[tuple[int, tuple[int, ...]]] = []

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return weights(n, dfs)

    monkeypatch.setattr(publish, "weights", record_weights)
    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)
    select = (lambda hits: hits[:5]) if paged else None
    with reader.pin(CTX, nonmatch) as token:
        indexed = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
        assert cat_opened, "catalogue read did not run"
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)

    assert indexed == per_source
    assert [ref["id"] for ref in indexed.missing] == ["S3"]
    assert indexed.searched == 2 and indexed.partial == 2
    assert observed == [(4 + 2, (1, 1))] * 2


@pytest.mark.parametrize("paged", [False, True], ids=["all", "paged"])
@pytest.mark.parametrize("target", ["nonmatch", "hit"])
@pytest.mark.parametrize("member", ["stale", "legacy"])
def test_index_ranked_scans_unusable_member(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, paged: bool, target: str, member: str,
) -> None:
    """R11a ranked opens a source when its catalogue member cannot be used."""
    hit_gen, _, nonmatch = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    victim = nonmatch if target == "nonmatch" else hit_gen
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        if member == "stale":
            db.execute("UPDATE catalogue_member SET lexical_hash = ? WHERE gen = ?", ("0" * 64, victim))
        else:
            db.execute("UPDATE catalogue_member SET legacy = 1 WHERE gen = ?", (victim,))

    reader = lexical_lab.open(trusted=False)
    cat_opened = _catalogue_opens(monkeypatch)
    opened = _lexical_opens(monkeypatch)
    real_weights = publish.weights
    observed: list[tuple[int, tuple[int, ...]]] = []

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return real_weights(n, dfs)

    monkeypatch.setattr(publish, "weights", record_weights)
    rank = publish.Ranking(10)
    select = (lambda hits: hits[:5]) if paged else None
    with reader.pin(CTX, nonmatch) as token:
        indexed = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
        assert cat_opened, "catalogue read did not run"
        assert victim in {path.split("/")[-2] for path in opened}
        indexed_weights = list(observed)
        observed.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
        per_source_weights = list(observed)

    assert indexed == per_source
    assert indexed_weights == per_source_weights


@pytest.mark.parametrize("paged", [False, True], ids=["all", "paged"])
def test_index_part_counts_equal_sum(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, paged: bool,
) -> None:
    """Partial weights count rows from catalogued members and uncatalogued members."""
    catalogued_hit, uncatalogued, nonmatch = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        db.execute("DELETE FROM catalogue_member WHERE gen = ?", (uncatalogued,))

    cat_opened = _catalogue_opens(monkeypatch)
    counted: list[str] = []
    observed: list[tuple[int, tuple[int, ...]]] = []
    part_counts = LexicalIndex.part_counts
    weights = publish.weights

    def record_counts(index: LexicalIndex, key: str, parts: Sequence[str]) -> tuple[int, tuple[int, ...]]:
        counted.append(key)
        return part_counts(index, key, parts)

    def record_weights(n: int, dfs: Sequence[int]) -> tuple[float, ...]:
        observed.append((n, tuple(dfs)))
        return weights(n, dfs)

    monkeypatch.setattr(LexicalIndex, "part_counts", record_counts)
    monkeypatch.setattr(publish, "weights", record_weights)
    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)
    select = (lambda hits: hits[:5]) if paged else None
    with reader.pin(CTX, nonmatch) as token:
        found = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
        assert cat_opened, "catalogue read did not run"
        indexed_counted = list(counted)
        indexed_weights = list(observed)
        observed.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
        per_source_weights = list(observed)

    assert found == per_source
    assert not found.stale and not found.missing
    assert found.searched == 3 and found.partial == 2
    assert {hit.unit_id for _, hit, _ in found.hits} == {"s1a", "s2a"}
    assert indexed_weights == [(4 + 2 + 3, (1, 1))]
    assert per_source_weights == [(4 + 2 + 3, (1, 1))]
    assert nonmatch not in indexed_counted
    if paged:
        assert indexed_counted == [uncatalogued]
        assert catalogued_hit not in indexed_counted


@pytest.mark.parametrize("size", [6, 12])
def test_ranked_catalogue_opens_bounded(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, size: int,
) -> None:
    """SS-8: ranked page lookup opens and qualifies only selected sources, bounded by page size."""
    page = 2
    parts = {
        i: ((f"m{i}", f"alpha item {i}\n".encode()),) if i <= size - 2 else ((f"n{i}", f"unrelated {i}\n".encode()),)
        for i in range(1, size + 1)
    }
    generations = publish_sources(lexical_lab, parts)
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    folders: list[str] = []
    real_folder = reader._source_folder

    def spy_folder(root, key):
        folders.append(key)
        return real_folder(root, key)

    monkeypatch.setattr(reader, "_source_folder", spy_folder)
    rank = publish.Ranking(page)

    def select(hits):
        return hits[:page]

    with reader.pin(CTX, generations[-1]) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        indexed_opens = list(opened)
        indexed_folders = list(folders)
        opened.clear()
        folders.clear()
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        control_opens = list(opened)
        control_folders = list(folders)

    selected_keys = {key for key, _, _ in indexed.hits[:page]}
    assert indexed == per_source
    assert not indexed.stale and not indexed.missing and not indexed.legacy
    assert indexed.searched == size
    assert len(selected_keys) == page
    assert len(indexed_opens) <= page, f"opens={len(indexed_opens)} folders={len(indexed_folders)}"
    assert {target.split("/")[-2] for target in indexed_opens} == selected_keys
    assert set(indexed_folders) == selected_keys
    assert len(control_opens) == size
    assert len(control_folders) == size


def test_ranked_catalogue_falls_back(lexical_lab: Lab) -> None:
    """SS-6: deleting a sole matching unit row from the catalogue falls back and restores the hit."""
    match_gen, _, last = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha unique\n"),),
        2: (("s2a", b"unrelated two\n"),),
        3: _NO_MATCH,
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        db.execute("DELETE FROM catalogue_units WHERE gen = ? AND unit_id = ?", (match_gen, "s1a"))

    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)

    def select(hits):
        return hits[:2]

    with reader.pin(CTX, last) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert {hit.unit_id for _, hit, _ in indexed.hits} == {"s1a"}


def _trace_catalogue_sql(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Capture every SQL statement executed on the ranked catalogue connection."""
    real_connect = sqlite3.connect
    traced: list[str] = []

    def connect(database, *args, **kwargs):
        conn = real_connect(database, *args, **kwargs)
        if str(database).partition("?")[0].endswith("/" + catalogue.NAME):
            conn.set_trace_callback(traced.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", connect)
    return traced


_WRITE_OR_DDL = re.compile(r"^\s*(CREATE|ALTER|DROP|INSERT|UPDATE|DELETE|REPLACE|PRAGMA|VACUUM|ATTACH)\b", re.I)
_FTS_INTERNAL = re.compile(r"('main'\.'catalogue_fts_(config|data|idx|docsize|content)'|^-- PRAGMA )")


def test_ranked_catalogue_fast_path_structural_proof(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-6/SS-7: healthy catalogue with superseded, removed, and legacy rows runs only fast-path totals."""
    # Publish S1 rev 1, S2 rev 1, S3 rev 1, then supersede S1 with rev 2 (rev 1 stays in catalogue).
    parts_map = {
        1: (("s1_old", b"alpha superseded\n"),),
        2: (("s2_rem", b"alpha removed\n"),),
        3: (("s3a", b"alpha current three\n"),),
        4: (("s1_new", b"alpha current one\n"),),
    }
    writer = lexical_lab.open(
        sources={1: "S1", 2: "S2", 3: "S3", 4: "S1"},
        parts=parts_map,
    )
    gens: list[str] = []
    for rev, sid in ((1, "S1"), (2, "S2"), (3, "S3"), (4, "S1")):
        event, evidence = inputs(rev, source_id=sid, parts=parts_map[rev])
        gens.append(writer.stage(CTX, event, evidence).generation)
        expected = gens[-2] if len(gens) > 1 else None
        assert writer.publish(CTX, event, evidence, expected=expected, lease=_claim_publish(lexical_lab.leases, event)).swapped
    # Simulate a removed generation whose intact catalogue rows remain while it is no longer in the manifest,
    # plus a healthy legacy member row (rows=0, legacy=1).
    with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as conn, conn:
        where = (CTX.namespace, gens[-1])
        (text,) = conn.execute(
            "SELECT manifest FROM publication_generation WHERE namespace = ? AND generation = ?", where
        ).fetchone()
        manifest = json.loads(text)
        manifest["carried"].pop(gens[1], None)
        conn.execute(
            "UPDATE publication_generation SET manifest = ? WHERE namespace = ? AND generation = ?",
            (json.dumps(manifest), *where),
        )
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        db.execute("INSERT INTO catalogue_member VALUES (?, ?, ?, ?)", ("a" * 64, "b" * 64, 0, 1))

    reader = lexical_lab.open(trusted=False)
    traced = _trace_catalogue_sql(monkeypatch)
    rank = publish.Ranking(2)
    select = lambda hits: hits[:2]

    with reader.pin(CTX, gens[-1]) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        statements = list(traced)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert {hit.unit_id for _, hit, _ in indexed.hits} == {"s1_new", "s3a"}
    top_level = [sql for sql in statements if not _FTS_INTERNAL.search(sql)]
    assert any("SUM(rows)" in sql for sql in top_level)
    assert any("COUNT(*) FROM catalogue_units" in sql for sql in top_level)
    assert any("COUNT(*) FROM catalogue_fts_docsize" in sql for sql in top_level)
    assert not any("LEFT JOIN catalogue_fts" in sql for sql in top_level), top_level
    assert not any(_WRITE_OR_DDL.match(sql) for sql in statements), statements


@pytest.mark.parametrize("fault", ["deleted_unit", "invalid_rows"])
def test_ranked_catalogue_slow_path_isolates_faulty_generation(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    """SS-6: slow-path isolation routes only the affected generation to file search."""
    g1, g2, g3, g4 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: (("s2a", b"alpha two\n"),),
        3: (("s3a", b"alpha three\n"),),
        4: _NO_MATCH,
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        if fault == "deleted_unit":
            db.execute("DELETE FROM catalogue_units WHERE gen = ? AND unit_id = ?", (g1, "s1a"))
        else:
            db.execute("UPDATE catalogue_member SET rows = -1 WHERE gen = ?", (g1,))

    reader = lexical_lab.open(trusted=False)
    traced = _trace_catalogue_sql(monkeypatch)
    opened = _lexical_opens(monkeypatch)
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]

    with reader.pin(CTX, g4) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        statements = list(traced)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert any("LEFT JOIN catalogue_fts" in sql for sql in statements)
    # Only g1 (faulty) and the selected hit's source (g1) are opened; g2, g3, g4 stay on catalogue.
    selected_keys = {key for key, _, _ in indexed.hits[:1]}
    assert g1 in opened_keys
    assert opened_keys <= (selected_keys | {g1})
    assert g4 not in opened_keys


def test_ranked_catalogue_companion_deleted_isolates_generation(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-6: deleting the sole-match FTS companion isolates only that generation and restores the hit."""
    g1, g2, g3, g4 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha unique\n"),),
        2: (("s2a", b"beta two\n"),),
        3: _NO_MATCH,
        4: (("s4a", b"unrelated four\n"),),
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        row_id, = db.execute("SELECT row_id FROM catalogue_units WHERE gen = ? AND unit_id = ?", (g1, "s1a")).fetchone()
        db.execute("DELETE FROM catalogue_fts WHERE rowid = ?", (row_id,))

    reader = lexical_lab.open(trusted=False)
    traced = _trace_catalogue_sql(monkeypatch)
    opened = _lexical_opens(monkeypatch)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]

    with reader.pin(CTX, g4) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        statements = list(traced)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert {hit.unit_id for _, hit, _ in indexed.hits} == {"s1a"}
    assert any("LEFT JOIN catalogue_fts" in sql for sql in statements)
    assert opened_keys == {g1}


def _delete_catalogue_fts_body(db: sqlite3.Connection, generation: str, unit_id: str) -> None:
    row_id, = db.execute(
        "SELECT row_id FROM catalogue_units WHERE gen = ? AND unit_id = ?", (generation, unit_id),
    ).fetchone()
    db.execute("DELETE FROM catalogue_fts_content WHERE id = ?", (row_id,))


@pytest.mark.parametrize("tier", ["full", "partial"])
def test_ranked_catalogue_content_shadow_row_deleted(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, tier: str,
) -> None:
    """SS-5/SS-6: deleting only catalogue_fts_content keeps totals equal and recovers via lookup-wide fallback."""
    g1, g2 = publish_sources(lexical_lab, {
        1: (
            ("s1a", b"alpha unique\n"),
            ("s1b", b"filler one\n"),
            ("s1c", b"filler two\n"),
            ("s1d", b"filler three\n"),
            ("s1e", b"filler four\n"),
        ),
        2: _NO_MATCH,
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        _delete_catalogue_fts_body(db, g1, "s1a")
        member_sum, = db.execute("SELECT SUM(rows) FROM catalogue_member").fetchone()
        unit_count, = db.execute("SELECT COUNT(*) FROM catalogue_units").fetchone()
        docsize_count, = db.execute("SELECT COUNT(*) FROM catalogue_fts_docsize").fetchone()
    assert member_sum == unit_count == docsize_count == 8

    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    query = "alpha" if tier == "full" else "alpha absentterm"
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]

    with reader.pin(CTX, g2) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert indexed == per_source
    assert {hit.unit_id for _, hit, _ in indexed.hits} == {"s1a"}
    assert opened_keys == {g1, g2}


@pytest.mark.parametrize("tamper", ["anchor", "body_rank", "partial_mask"])
def test_ranked_catalogue_verifies_selected_rows(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, tamper: str,
) -> None:
    """SS-5: selected-row disagreement in an intact source triggers lookup-wide fallback."""
    g1, g2, g3 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one two three\n"), ("s1b", b"filler a\n"), ("s1c", b"filler b\n"), ("s1d", b"filler c\n")),
        2: (("s2a", b"gamma four\n"), ("s2b", b"filler d\n")),
        3: (*_NO_MATCH, ("s3d", b"delta five\n")),
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        row_id, raw_anchor = db.execute(
            "SELECT row_id, anchor FROM catalogue_units WHERE gen = ? AND unit_id = ?", (g1, "s1a")
        ).fetchone()
        if tamper == "anchor":
            anchor = json.loads(raw_anchor)
            anchor["start_byte"] = 1
            db.execute("UPDATE catalogue_units SET anchor = ? WHERE row_id = ?", (json.dumps(anchor), row_id))
        elif tamper == "body_rank":
            db.execute("DELETE FROM catalogue_fts WHERE rowid = ?", (row_id,))
            db.execute(
                "INSERT INTO catalogue_fts (rowid, body, compact, grams, cgrams) VALUES (?, ?, ?, ?, ?)",
                (row_id, "alpha", "alpha", "", ""),
            )
        else:
            # Make s1a appear to match both alpha and gamma in the catalogue (wrong partial mask).
            db.execute("DELETE FROM catalogue_fts WHERE rowid = ?", (row_id,))
            db.execute(
                "INSERT INTO catalogue_fts (rowid, body, compact, grams, cgrams) VALUES (?, ?, ?, ?, ?)",
                (row_id, "alpha gamma one two", "alpha gamma one two", "", ""),
            )

    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    query = "alpha" if tamper != "partial_mask" else "alpha gamma delta"
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]

    with reader.pin(CTX, g3) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert indexed == per_source
    # Lookup-wide fallback opens all sources (including nonmatch g3/g2).
    assert opened_keys == {g1, g2, g3}


@pytest.mark.parametrize("case", ["stats_contributor_revoked", "revocation_promotes_unverified"])
def test_ranked_catalogue_rechecks_visibility(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, case: str,
) -> None:
    """SS-5: revoking a catalogue stats contributor or promoting an unverified hit returns stale."""
    if case == "stats_contributor_revoked":
        gens = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
        query = "alpha gamma"
        revoke_id = "S3"  # unselected catalogued nonmatch contributing partial statistics
        rank = publish.Ranking(10)
    else:
        gens = publish_sources(lexical_lab, {
            1: (("s1a", b"alpha one\n"),),
            2: (("s2a", b"alpha two\n"),),
            3: (("s3a", b"alpha three\n"),),
        })
        query = "alpha"
        revoke_id = "S1"  # selected and verified; revoking promotes unverified S2 into hits[:1]
        rank = publish.Ranking(1)

    reader = lexical_lab.open(trusted=False)
    real_folder, real_visible = reader._source_folder, reader._visible
    revoked = {"flag": False}

    def folder(root, key):
        revoked["flag"] = True
        return real_folder(root, key)

    def gated(ctx, refs):
        return tuple(ref for ref in real_visible(ctx, refs) if not (revoked["flag"] and ref["id"] == revoke_id))

    monkeypatch.setattr(reader, "_source_folder", folder)
    monkeypatch.setattr(reader, "_visible", gated)
    with reader.pin(CTX, gens[-1]) as token:
        found = reader.search_pinned(CTX, token, query, rank=rank, select=lambda hits: hits[:1])

    assert revoked["flag"] is True
    assert found == publish.PinnedLookup((), (), True)


def test_ranked_catalogue_served_hash_mismatch_drops_and_reranks(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-5/SS-6: bit-flip on a served catalogue source drops it, reports missing, and reranks replacements."""
    g1, g2, g3 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: (("s2a", b"alpha two\n"),),
        3: (("s3a", b"alpha three\n"),),
    })
    _rewrite(lexical_lab.root / publish._PROJECTIONS / g1 / publish._LEXICAL, _flip)

    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]

    with reader.pin(CTX, g3) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert [ref["id"] for ref in indexed.missing] == ["S1"]
    assert indexed.searched == 2
    assert {hit.unit_id for _, hit, _ in indexed.hits} == {"s2a", "s3a"}
    # Only g1 (failed hash) and g2 (verified replacement) were opened; g3 stayed on catalogue.
    assert opened_keys == {g1, g2}


@pytest.mark.parametrize("fault", ["bad_json", "bad_source", "duplicate_id", "missing_partial_body"])
def test_ranked_catalogue_malformed_rows_and_missing_partial_body(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    """SS-6: malformed matching rows, duplicate logical IDs, or missing partial body trigger lookup-wide fallback."""
    g1, g2, g3 = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        row_id, raw_anchor = db.execute(
            "SELECT row_id, anchor FROM catalogue_units WHERE gen = ? AND unit_id = ?", (g1, "s1a")
        ).fetchone()
        if fault == "bad_json":
            db.execute("UPDATE catalogue_units SET anchor = '{bad' WHERE row_id = ?", (row_id,))
        elif fault == "bad_source":
            anchor = json.loads(raw_anchor)
            anchor["source"]["id"] = "S99"
            db.execute("UPDATE catalogue_units SET anchor = ? WHERE row_id = ?", (json.dumps(anchor), row_id))
        elif fault == "duplicate_id":
            new_id = db.execute(
                "INSERT INTO catalogue_units (gen, unit_id, anchor) VALUES (?, ?, ?)",
                (g1, "s1a", raw_anchor),
            ).lastrowid
            db.execute(
                "INSERT INTO catalogue_fts (rowid, body, compact, grams, cgrams) VALUES (?, ?, ?, ?, ?)",
                (new_id, "alpha one", "alpha one", "", ""),
            )
            db.execute("UPDATE catalogue_member SET rows = rows + 1 WHERE gen = ?", (g1,))

    if fault == "missing_partial_body":
        real_masks = catalogue.RankedCatalogue.part_masks

        def poison_masks(self, eligible, clauses, informative, query, on_batch=None):
            result = real_masks(self, eligible, clauses, informative, query, on_batch=on_batch)
            # Inject a nonexistent rowid into g1's masks so facts_for_rowids misses a candidate row.
            result.setdefault(g1, {})[999999] = 1 << informative[0]
            return result

        monkeypatch.setattr(catalogue.RankedCatalogue, "part_masks", poison_masks)

    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    query = "alpha" if fault != "missing_partial_body" else "alpha gamma"
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]

    with reader.pin(CTX, g3) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert indexed == per_source
    assert opened_keys == {g1, g2, g3}


def test_ranked_catalogue_probes_stamp_once(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, victim = publish_sources(lexical_lab, {1: (("s1a", b"alpha one\n"),), 2: _NO_MATCH})
    folder = lexical_lab.root / publish._PROJECTIONS / victim
    lexical = folder / publish._LEXICAL
    folder_key = os.path.normcase(os.fspath(folder))
    lexical_key = os.path.normcase(os.fspath(lexical))
    probes = {folder_key: 0, lexical_key: 0}
    real_stat = os.stat
    real_lstat = os.lstat

    def record_probe(path):
        if isinstance(path, (str, bytes, os.PathLike)):
            key = os.path.normcase(os.fsdecode(path))
            if key in probes:
                probes[key] += 1

    def spy_stat(path, *args, **kwargs):
        if kwargs.get("follow_symlinks") is False:
            record_probe(path)
        return real_stat(path, *args, **kwargs)

    def spy_lstat(path, *args, **kwargs):
        record_probe(path)
        return real_lstat(path, *args, **kwargs)

    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:1]
    with reader.pin(CTX, victim) as token:
        with monkeypatch.context() as lookup:
            cat_opened = _catalogue_opens(lookup)
            opened = _lexical_opens(lookup)
            lookup.setattr(os, "stat", spy_stat)
            lookup.setattr(os, "lstat", spy_lstat)
            indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

        assert cat_opened, "catalogue read did not run"
        assert victim not in {path.split("/")[-2] for path in opened}, "victim lexical index was opened"
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert indexed == per_source
    assert probes[lexical_key] == 1, f"victim lexical file got {probes[lexical_key]} probes, expected 1"
    assert probes[folder_key] == 1, f"victim source folder got {probes[folder_key]} probes, expected 1"


def test_ranked_catalogue_reports_hard_linked_lexical_file_missing(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, victim = publish_sources(lexical_lab, {1: (("s1a", b"alpha one\n"),), 2: _NO_MATCH})
    lexical = lexical_lab.root / publish._PROJECTIONS / victim / publish._LEXICAL
    alias = lexical.with_name("lexical-hard-link")
    reader = lexical_lab.open(trusted=False)
    cat_opened = _catalogue_opens(monkeypatch)
    opened = _lexical_opens(monkeypatch)

    os.link(lexical, alias)
    try:
        with reader.pin(CTX, victim) as token:
            found = reader.search_pinned(
                CTX, token, "alpha", rank=publish.Ranking(10), select=lambda hits: hits[:1],
            )
    finally:
        alias.unlink()

    assert cat_opened, "catalogue read did not run"
    assert victim not in {path.split("/")[-2] for path in opened}
    assert not found.stale
    assert [ref["id"] for ref in found.missing] == ["S2"]
    assert found.searched == 1
    assert {key for key, _, _ in found.hits} == {first}


@pytest.mark.parametrize("kind", ["reparse", "non_dir", "changed_stamp", "no_stamp"])
def test_ranked_catalogue_linked_folder_on_unselected_member(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, kind: str,
) -> None:
    """SS-5/SS-6: linked/non-plain folder, changed stamp, or missing stamp routes only that member to file fallback."""
    g1, g2, g3 = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    folder = lexical_lab.root / publish._PROJECTIONS / g3
    outside = lexical_lab.root.parent / f"linked-unselected-{kind}"
    reader = lexical_lab.open(trusted=False)
    created_link = False
    opened = _lexical_opens(monkeypatch)
    cat_counted: list[set[str]] = []
    file_counted: list[str] = []
    real_cat_counts = catalogue.partial_part_counts
    real_file_counts = LexicalIndex.part_counts

    def spy_cat_counts(db, eligible, clauses, on_batch=None):
        cat_counted.append(set(eligible))
        return real_cat_counts(db, eligible, clauses, on_batch=on_batch)

    def spy_file_counts(self: LexicalIndex, key: str, parts: Sequence[str]):
        file_counted.append(key)
        return real_file_counts(self, key, parts)

    monkeypatch.setattr(catalogue, "partial_part_counts", spy_cat_counts)
    monkeypatch.setattr(LexicalIndex, "part_counts", spy_file_counts)
    try:
        if kind == "no_stamp":
            with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as conn, conn:
                where = (CTX.namespace, g3)
                (text,) = conn.execute(
                    "SELECT manifest FROM publication_generation WHERE namespace = ? AND generation = ?", where
                ).fetchone()
                manifest = json.loads(text)
                manifest.pop("lexical_stat", None)
                conn.execute(
                    "UPDATE publication_generation SET manifest = ? WHERE namespace = ? AND generation = ?",
                    (json.dumps(manifest), *where),
                )
        elif kind == "changed_stamp":
            lexical = folder / publish._LEXICAL
            info = lexical.stat()
            os.utime(lexical, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
        elif kind == "non_dir":
            folder.rename(outside)
            folder.write_bytes(b"not a directory")
        else:
            try:
                folder.rename(outside)
                if os.name == "nt":
                    from _winapi import CreateJunction

                    CreateJunction(str(outside), str(folder))
                else:
                    os.symlink(outside, folder)
                created_link = True
            except (OSError, PermissionError):
                # Sandbox denies junction creation: restore folder and simulate reparse-point lstat + handle refusal.
                if outside.exists() and not folder.exists():
                    outside.rename(folder)
                real_lstat = Path.lstat
                real_staged = reader._staged

                def reparse_lstat(self: Path):
                    info = real_lstat(self)
                    if self == folder:
                        return SimpleNamespace(
                            st_mode=info.st_mode,
                            st_nlink=info.st_nlink,
                            st_file_attributes=getattr(info, "st_file_attributes", 0)
                            | stat.FILE_ATTRIBUTE_REPARSE_POINT,
                        )
                    return info

                def refuse_staged(root, key):
                    if key == g3:
                        raise NotFound("Publication path unavailable")
                    return real_staged(root, key)

                monkeypatch.setattr(Path, "lstat", reparse_lstat)
                monkeypatch.setattr(reader, "_staged", refuse_staged)

        rank = publish.Ranking(10)
        select = lambda hits: hits[:2]
        with reader.pin(CTX, g3) as token:
            indexed = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
            opened_keys = {path.split("/")[-2] for path in opened}
            indexed_cat_counted = list(cat_counted)
            indexed_file_counted = list(file_counted)
            _drop_catalogue(lexical_lab.root)
            per_source = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)

        assert indexed == per_source
        assert indexed_cat_counted == [{g1, g2}]
        if kind in ("changed_stamp", "no_stamp"):
            assert not indexed.missing
            assert indexed.searched == 3
            assert g3 in opened_keys
            assert indexed_file_counted == [g3]
        else:
            assert [ref["id"] for ref in indexed.missing] == ["S3"]
            assert indexed.searched == 2
            assert indexed_file_counted == []
            assert g3 not in opened_keys
    finally:
        if kind == "non_dir":
            if folder.is_file():
                folder.unlink()
            if outside.exists() and not folder.exists():
                outside.rename(folder)
        elif created_link:
            if folder.exists() or folder.is_symlink():
                if os.name == "nt":
                    folder.rmdir()
                else:
                    folder.unlink()
            if outside.exists() and not folder.exists():
                outside.rename(folder)


def test_ranked_catalogue_legacy_flagged_on_confirmation_probe(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-6: a current catalogue member flagged legacy on confirmation triggers lookup-wide fallback."""
    g1, g2, g3 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: (("s2a", b"alpha two\n"),),
        3: _NO_MATCH,
    })
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    real_legacy = LexicalIndex.legacy.fget
    flagged = {"once": False}

    def probe_legacy(self: LexicalIndex) -> bool:
        if not flagged["once"]:
            flagged["once"] = True
            return True
        return real_legacy(self)

    monkeypatch.setattr(LexicalIndex, "legacy", property(probe_legacy))
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]

    with reader.pin(CTX, g3) as token:
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert flagged["once"] is True
    assert indexed == per_source
    assert opened_keys == {g1, g2, g3}


@pytest.mark.parametrize("fault", ["busy", "corrupt"])
def test_ranked_catalogue_busy_read_falls_back(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    """SS-6: a busy or unreadable catalogue falls back to file search and leaves the catalogue intact."""
    g1, g2, g3 = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    cat_path = _catalogue_file(lexical_lab.root)
    if fault == "corrupt":
        cat_path.write_bytes(b"not a sqlite database")
    before_bytes = cat_path.read_bytes()

    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]

    if fault == "busy":
        with closing(sqlite3.connect(cat_path, isolation_level=None)) as locker:
            locker.execute("BEGIN EXCLUSIVE")
            try:
                with reader.pin(CTX, g3) as token:
                    indexed = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
            finally:
                locker.execute("ROLLBACK")
    else:
        with reader.pin(CTX, g3) as token:
            indexed = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)

    assert {path.split("/")[-2] for path in opened} == {g1, g2, g3}
    assert cat_path.read_bytes() == before_bytes
    with reader.pin(CTX, g3) as token:
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha gamma", rank=rank, select=select)
    assert indexed == per_source


@pytest.mark.parametrize("fault", ["storage_fault", "rebuild_required"])
def test_ranked_catalogue_propagates_authoritative_fault_and_rebuild_required(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, fault: str,
) -> None:
    """SS-6: authoritative storage faults and rebuild-required errors propagate instead of falling back."""
    g1, g2 = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: (("s2a", b"alpha two\n"),),
    })
    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]

    if fault == "storage_fault":
        real_connect = publish._connect

        def failing_connect(path, *args, **kwargs):
            if str(path).endswith(publish._LEXICAL):
                raise OSError(errno.EIO, "simulated authoritative I/O fault")
            return real_connect(path, *args, **kwargs)

        monkeypatch.setattr(publish, "_connect", failing_connect)
        with reader.pin(CTX, g2) as token, pytest.raises(OSError, match="simulated authoritative I/O fault"):
            reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
    else:
        with closing(sqlite3.connect(lexical_lab.root / publish._STATE)) as conn, conn:
            where = (CTX.namespace, g2)
            (text,) = conn.execute(
                "SELECT manifest FROM publication_generation WHERE namespace = ? AND generation = ?", where
            ).fetchone()
            manifest = json.loads(text)
            manifest["verified_lexical_hash"] = ""
            conn.execute(
                "UPDATE publication_generation SET manifest = ? WHERE namespace = ? AND generation = ?",
                (json.dumps(manifest), *where),
            )
        with reader.pin(CTX, g2) as token, pytest.raises(RuntimeError, match="rebuild required"):
            reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)


def _normalize_sql(sql: str) -> str:
    """Replace SQL literals and IN parameter lists so tests pin query shapes."""
    text = " ".join(sql.split())
    text = re.sub(r"'(?:''|[^'])*'", "?", text)
    text = re.sub(r"\b\d+\b", "?", text)
    return re.sub(r"\bIN\s*\(\s*\?(?:\s*,\s*\?)*\s*\)", "IN (?...)", text)


_FULL_SQL_SHAPES = [
    "BEGIN DEFERRED",
    "SELECT gen, lexical_hash, rows, legacy FROM catalogue_member WHERE gen IN (?...)",
    "SELECT COALESCE(SUM(rows), ?), COALESCE(SUM(CASE WHEN typeof(rows) != ? OR rows < ? THEN ? ELSE ? END), ?) FROM catalogue_member",
    "SELECT COUNT(*) FROM catalogue_units",
    "SELECT COUNT(*) FROM catalogue_fts_docsize",
    "SELECT gen, unit_id, anchor FROM catalogue_units WHERE unit_id = ? AND gen IN (?...)",
    "SELECT u.gen, u.unit_id, u.anchor, catalogue_fts.body FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid WHERE catalogue_fts MATCH ? AND u.unit_id <> ?",
    "ROLLBACK",
]
_PARTIAL_SQL_SHAPES = [
    *_FULL_SQL_SHAPES[:-1],
    "SELECT u.gen, COUNT(*) FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid WHERE catalogue_fts MATCH ? GROUP BY u.gen",
    "SELECT u.gen, COUNT(*) FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid WHERE catalogue_fts MATCH ? GROUP BY u.gen",
    "SELECT u.gen, catalogue_fts.rowid FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid WHERE catalogue_fts MATCH ? AND u.unit_id <> ?",
    "SELECT u.gen, catalogue_fts.rowid FROM catalogue_fts CROSS JOIN catalogue_units AS u ON u.row_id = catalogue_fts.rowid WHERE catalogue_fts MATCH ? AND u.unit_id <> ?",
    "SELECT u.row_id, u.gen, u.unit_id, u.anchor, f.body FROM catalogue_units AS u JOIN catalogue_fts AS f ON f.rowid = u.row_id WHERE u.row_id IN (?...)",
    "ROLLBACK",
]


@pytest.mark.parametrize("mode", ["full_filled", "partial_underfilled"])
def test_ranked_catalogue_sql_trace_and_no_writes(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    """SS-7/SS-8: trace SQL and opens for full-filled vs underfilled partial queries; zero DDL/writes."""
    gens = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"), ("s1b", b"filler one\n"), ("s1c", b"filler two\n"), ("s1d", b"filler three\n")),
        2: (("s2a", b"alpha two\n"), ("s2b", b"gamma two\n")),
        3: (("s3a", b"alpha three\n"),),
        4: _NO_MATCH,
    })
    reader = lexical_lab.open(trusted=False)
    traced = _trace_catalogue_sql(monkeypatch)
    opened = _lexical_opens(monkeypatch)
    cat_part_calls: list[tuple] = []
    real_part_counts = catalogue.partial_part_counts

    def spy_part_counts(db, eligible, clauses, on_batch=None):
        cat_part_calls.append((len(eligible), tuple(clauses)))
        return real_part_counts(db, eligible, clauses, on_batch=on_batch)

    monkeypatch.setattr(catalogue, "partial_part_counts", spy_part_counts)
    select = lambda hits: hits[:2]

    if mode == "full_filled":
        query, rank = "alpha", publish.Ranking(2)
    else:
        query, rank = "alpha gamma", publish.Ranking(10)

    with reader.pin(CTX, gens[-1]) as token:
        found = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert not found.stale and not found.missing and not found.legacy
    assert not any(_WRITE_OR_DDL.match(sql) for sql in traced), traced
    assert len(opened) == len({key for key, _, _ in found.hits[:2]})
    top_level = [sql for sql in traced if not _FTS_INTERNAL.search(sql)]
    normalized = [_normalize_sql(sql) for sql in top_level]
    if mode == "full_filled":
        assert cat_part_calls == []
        assert len(top_level) == 8, top_level  # BEGIN, members, 3 totals, literal, full, ROLLBACK
        assert normalized == _FULL_SQL_SHAPES
    else:
        assert len(cat_part_calls) == 1
        assert found.partial > 0
        # BEGIN, members, 3 totals, literal, full, 2 part_counts, 2 part_masks, 1 facts_for_rowids, ROLLBACK = 13
        assert len(top_level) == 13, top_level
        assert normalized == _PARTIAL_SQL_SHAPES


@pytest.mark.parametrize("replay", [False, True], ids=["normal", "replay"])
def test_ranked_catalogue_connection_is_read_only_and_closed(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, replay: bool,
) -> None:
    matching, nonmatching = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: _NO_MATCH,
    })
    if replay:
        with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
            _delete_catalogue_fts_body(db, matching, "s1a")

    reader = lexical_lab.open(trusted=False)
    opened_sources = _lexical_opens(monkeypatch)
    real_connect = sqlite3.connect
    connections: list[tuple[str, bool, sqlite3.Connection]] = []

    def connect(database, *args, **kwargs):
        conn = real_connect(database, *args, **kwargs)
        target, _, query = str(database).partition("?")
        if target.endswith("/" + catalogue.NAME):
            connections.append((query, kwargs.get("uri", False), conn))
        return conn

    monkeypatch.setattr(sqlite3, "connect", connect)
    select = lambda hits: hits[:1]
    with reader.pin(CTX, nonmatching) as token:
        found = reader.search_pinned(CTX, token, "alpha", rank=publish.Ranking(1), select=select)
        assert len(connections) == 1
        query, uri, conn = connections[0]
        assert uri and "mode=ro" in query.split("&")
        with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
            conn.execute("SELECT 1")

    assert [hit.unit_id for _, hit, _ in select(found.hits)] == ["s1a"]
    assert (nonmatching in {path.split("/")[-2] for path in opened_sources}) == replay


def test_ranked_catalogue_common_plus_absent_opens_no_sources(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-8: a healthy query with no full hit or partial floor opens no lexical files."""
    generations = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"), ("s1b", b"alpha two\n")),
        2: _NO_MATCH,
    })
    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]
    query = "alpha absentterm"

    with reader.pin(CTX, generations[-1]) as token:
        cat_opened = _catalogue_opens(monkeypatch)
        opened = _lexical_opens(monkeypatch)
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        indexed_opens = list(opened)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert cat_opened, "catalogue read did not run"
    assert indexed == per_source
    assert not indexed.stale and indexed.searched == len(generations)
    assert not indexed.hits and indexed.partial == 0
    assert indexed_opens == []


@pytest.mark.parametrize(("unit_id", "fault", "value"), [
    pytest.param("s1a", "reversed_range", None, id="reversed_range"),
    pytest.param("s1a", "missing_end_byte", None, id="missing_end_byte"),
    pytest.param("s1a", "equal_offsets", None, id="equal_offsets_page_one"),
    pytest.param("s1b", "equal_offsets", None, id="equal_offsets_unselected"),
    pytest.param("s1b", "quote_hash", 42, id="quote_hash_type"),
    pytest.param("s1b", "quote_hash", "g" * 64, id="quote_hash_format"),
    pytest.param("s1b", "parser_fp", 42, id="parser_fp_type"),
    pytest.param("s1b", "parser_fp", "f" * 63, id="parser_fp_format"),
    pytest.param("s1b", "origin", "source", id="extra_origin_unselected"),
    pytest.param("s1b", "unit_id", "", id="empty_unit_id_unselected"),
])
def test_ranked_catalogue_malformed_unselected_anchor_replays(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, unit_id: str, fault: str, value: int | str | None,
) -> None:
    """SS-6: replay for malformed matching rows even when the catalogue page verifies."""
    first_body = b"alpha one\n"
    generation, = publish_sources(lexical_lab, {
        1: (("s1a", first_body), ("s1b", b"alpha two\n")),
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        if fault == "unit_id":
            db.execute(
                "UPDATE catalogue_units SET unit_id = ? WHERE gen = ? AND unit_id = ?",
                (value, generation, unit_id),
            )
        else:
            raw_anchor, = db.execute(
                "SELECT anchor FROM catalogue_units WHERE gen = ? AND unit_id = ?", (generation, unit_id)
            ).fetchone()
            anchor = json.loads(raw_anchor)
            if fault in {"quote_hash", "parser_fp", "origin"}:
                anchor[fault] = value
            else:
                # Both hits have equal body ranks. This offset puts s1a behind s1b if s1a is corrupted.
                anchor["start_byte"] = len(first_body) + 1
                if fault == "equal_offsets":
                    anchor["end_byte"] = anchor["start_byte"]
                elif fault == "missing_end_byte":
                    del anchor["end_byte"]
            db.execute(
                "UPDATE catalogue_units SET anchor = ? WHERE gen = ? AND unit_id = ?",
                (json.dumps(anchor), generation, unit_id),
            )

    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]
    scanned: list[str] = []
    real_full_facts = LexicalIndex.full_facts

    def full_facts(index, key, query, plan):
        # Catalogue confirmation reads only the selected row. Replay searches the source for all full hits.
        scanned.append(key)
        return real_full_facts(index, key, query, plan)

    with reader.pin(CTX, generation) as token:
        with monkeypatch.context() as patch:
            patch.setattr(LexicalIndex, "full_facts", full_facts)
            indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert [hit.unit_id for _, hit, _ in select(per_source.hits)] == ["s1a"]
    assert select(indexed.hits) == select(per_source.hits)
    assert scanned == [generation], "malformed catalogue row did not trigger full file replay"
    assert indexed == per_source


def test_ranked_catalogue_docsize_row_deleted_isolates_generation(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-6: a missing FTS docsize row routes its generation to the source file."""
    first, damaged = publish_sources(lexical_lab, {
        1: (("s1a", b"alpha one\n"),),
        2: (("s2a", b"unrelated two\n"),),
    })
    with closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db, db:
        row_id, = db.execute(
            "SELECT row_id FROM catalogue_units WHERE gen = ? AND unit_id = ?", (damaged, "s2a")
        ).fetchone()
        deleted = db.execute("DELETE FROM catalogue_fts_docsize WHERE id = ?", (row_id,))
        assert deleted.rowcount == 1

    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(1)
    select = lambda hits: hits[:1]
    with reader.pin(CTX, damaged) as token:
        cat_opened = _catalogue_opens(monkeypatch)
        opened = _lexical_opens(monkeypatch)
        indexed = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "alpha", rank=rank, select=select)

    assert cat_opened, "catalogue read did not run"
    assert indexed == per_source
    assert {key for key, _, _ in select(indexed.hits)} == {first}
    assert damaged in opened_keys


def test_ranked_catalogue_partial_part_counts_error_replays(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SS-6: a failed catalogue part-count read replays the paged lookup from the source files."""
    generations = publish_sources(lexical_lab, {**PARTIAL_PARTS, 3: _NO_MATCH})
    reader = lexical_lab.open(trusted=False)
    opened = _lexical_opens(monkeypatch)
    count_attempts: list[tuple[str, ...]] = []

    def fail_part_counts(db, eligible, clauses, on_batch=None):
        count_attempts.append(tuple(clauses))
        raise sqlite3.OperationalError("simulated catalogue part-count read failure")

    monkeypatch.setattr(catalogue, "partial_part_counts", fail_part_counts)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:2]
    query = "alpha gamma"
    with reader.pin(CTX, generations[-1]) as token:
        indexed = reader.search_pinned(CTX, token, query, rank=rank, select=select)
        opened_keys = {path.split("/")[-2] for path in opened}
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, query, rank=rank, select=select)

    assert len(count_attempts) == 1
    assert indexed == per_source
    assert indexed.partial == 2
    assert opened_keys == set(generations)


def test_ranked_catalogue_partial_skips_legacy_member_and_reports_legacy(
    lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Partial tier excludes a member recorded as legacy and reports it with file-path parity."""
    old_gen, new_gen = publish_sources(lexical_lab, {
        1: (("old1", b"watermark old\n"), ("old2", b"filler zero\n")),
        2: (
            ("new1", b"watermark new\n"),
            ("new2", b"filler one\n"),
            ("new3", b"filler two\n"),
            ("new4", b"filler three\n"),
        ),
    })
    real_legacy = LexicalIndex.legacy.fget

    def mark_old_legacy(self: LexicalIndex) -> bool:
        if any(old_gen in (path or "") for _, _, path in self._db.execute("PRAGMA database_list")):
            return True
        return real_legacy(self)

    monkeypatch.setattr(LexicalIndex, "legacy", property(mark_old_legacy))
    source_path = lexical_lab.root / publish._PROJECTIONS / old_gen / publish._LEXICAL
    with (
        closing(sqlite3.connect(_catalogue_file(lexical_lab.root))) as db,
        closing(sqlite3.connect(source_path)) as source,
    ):
        digest, _, _ = catalogue.members(db, [old_gen])[old_gen]
        catalogue.add(db, old_gen, digest, source)
        assert catalogue.members(db, [old_gen])[old_gen] == (digest, 0, 1)

    reader = lexical_lab.open(trusted=False)
    rank = publish.Ranking(10)
    select = lambda hits: hits[:10]

    with reader.pin(CTX, new_gen) as token:
        indexed = reader.search_pinned(CTX, token, "watermark zzzq", rank=rank, select=select)
        _drop_catalogue(lexical_lab.root)
        per_source = reader.search_pinned(CTX, token, "watermark zzzq", rank=rank, select=select)

    assert indexed == per_source
    assert not indexed.stale and not indexed.missing
    assert indexed.partial == 1
    assert [(key, hit.unit_id) for key, hit, _ in indexed.hits] == [(new_gen, "new1")]
    assert [ref["id"] for ref in indexed.legacy] == ["S1"]
