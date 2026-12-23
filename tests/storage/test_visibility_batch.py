"""Lane VISBATCH: one visibility call per search phase; capture refs resolved in one batch (wave 1240)."""

import json
import sqlite3
from contextlib import closing, contextmanager

import pytest

from cognia.contracts.ports import CaptureContext, NotFound
from cognia.storage import publish
from cognia.storage.capture import SQLiteCaptureStore
from tests.storage.test_publish import CTX, Lab, _claim_publish, inputs, lexical_lab  # noqa: F401


def publish_many(lab: Lab, count: int, hits=None) -> list[str]:
    """Publish S1..S<count> (one unit each) and return their generation keys in order.

    Sources in `hits` (all when None) hold the word "needle"; the rest hold "filler".
    Carry checks are skipped during this set-up only, so a large store builds quickly.
    """
    parts = {r: ((f"u{r}", b"needle\n" if hits is None or r in hits else b"filler\n"),)
             for r in range(1, count + 1)}
    writer = lab.open(sources={r: f"S{r}" for r in parts}, parts=parts)
    real = writer._staged

    def fast(root, key, *, create=False):
        if create:
            return real(root, key, create=True)
        return publish.StagedGeneration(key, root / publish._PROJECTIONS / key / publish._LEXICAL)

    generations: list[str] = []
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(writer, "_staged", fast)
        patch.setattr(publish, "_verified_and_intact", lambda staged, artifact: True)
        for revision in sorted(parts):
            event, evidence = inputs(revision, source_id=f"S{revision}", parts=parts[revision])
            generations.append(writer.stage(CTX, event, evidence).generation)
            expected = generations[-2] if len(generations) > 1 else None
            lease = _claim_publish(lab.leases, event)
            assert writer.publish(CTX, event, evidence, expected=expected, lease=lease).swapped
    return generations


def search(reader, token: str, query: str, path: str):
    rank = None if path == "rank" else publish.Ranking(10)
    return reader.search_pinned(CTX, token, query, rank=rank)


def hit_keys(found) -> list[str]:
    return sorted(key for key, _, _ in found.hits)


@pytest.mark.parametrize("path", ["rank", "ranked"])
@pytest.mark.parametrize("count", [3, 30])
def test_search_visibility_calls_bounded(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch,
                                         count: int, path: str) -> None:
    generations = publish_many(lexical_lab, count, hits={1, 2})
    reader = lexical_lab.open(trusted=False)
    visible = reader._visible
    calls: list[int] = []

    def counting(ctx, refs):
        calls.append(len(refs))
        return visible(ctx, refs)

    monkeypatch.setattr(reader, "_visible", counting)
    with reader.pin(CTX, generations[-1]) as token:
        calls.clear()
        found = search(reader, token, "needle", path)

    assert not found.stale
    assert hit_keys(found) == sorted(generations[:2])
    assert len(calls) == 2, f"visible called {len(calls)} times with ref counts {calls}"


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_hidden_source_never_opened(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    monkeypatch.setattr(lexical_lab, "visible",
                        lambda ctx, refs: tuple(r for r in Lab.visible(lexical_lab, ctx, refs) if r["id"] != "S2"))
    reader = lexical_lab.open(trusted=False)
    staged = reader._staged
    opened: list[str] = []

    def watching(root, key):
        opened.append(key)
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", watching)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale
    assert generations[1] not in opened
    assert hit_keys(found) == sorted([generations[0], generations[2]])
    assert found.missing == () and found.searched == 2
    assert "S2" not in repr(found)


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_revoked_during_scan_dropped(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    revoked = {"S1": False}
    monkeypatch.setattr(lexical_lab, "visible", lambda ctx, refs: tuple(
        r for r in Lab.visible(lexical_lab, ctx, refs) if not (revoked["S1"] and r["id"] == "S1")))
    reader = lexical_lab.open(trusted=False)
    staged = reader._staged

    def watching(root, key):
        revoked["S1"] = True  # revoked once the scan has started
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", watching)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert not found.stale
    assert hit_keys(found) == sorted(generations[1:])
    assert all(ref["id"] != "S1" for ref in (*found.missing, *found.legacy))


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_epoch_change_mid_scan_hides_all(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    reader = lexical_lab.open(trusted=False)
    staged = reader._staged

    def watching(root, key):
        if lexical_lab.epoch == CTX.policy_epoch:
            lexical_lab.epoch += 1
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", watching)
    with reader.pin(CTX, generations[-1]) as token:
        found = search(reader, token, "needle", path)

    assert (found.hits, found.missing, found.legacy) == ((), (), ())


# --- SQLiteCaptureStore.resolve_sources ---------------------------------------------------------

NS = "ns-batch"
SCOPES = ("s",)
DIGEST = "a" * 64


def _scope_ids(scopes) -> str:
    return json.dumps(sorted(set(scopes)), separators=(",", ":"))


def _seed_capture(path) -> None:
    SQLiteCaptureStore(path)  # installs the schema
    with closing(sqlite3.connect(path)) as db, db:
        for scopes in (SCOPES, ("other",)):
            db.execute("INSERT INTO raw_object VALUES (?, ?, ?, ?, ?)", (NS, _scope_ids(scopes), DIGEST, 1, b"x"))
        for n in range(900):
            scopes = ("other",) if n >= 880 else SCOPES
            kind = "path" if n % 3 else "url"
            db.execute("INSERT INTO source VALUES (?, ?, ?, ?, ?, ?)",
                       (f"src-{n}", NS, _scope_ids(scopes), kind, f"root-{n % 4}", f"key-{n}"))
            for revision in range(1, 2 + n % 2):
                db.execute("INSERT INTO source_version (source_id, revision, namespace, scope_ids, raw_hash) "
                           "VALUES (?, ?, ?, ?, ?)", (f"src-{n}", revision, NS, _scope_ids(scopes), DIGEST))


def _mixed_refs() -> list[dict]:
    refs = []
    for n in range(850):  # captured in scope (odd n also have revision 2)
        refs.append({"namespace": NS, "kind": "source_version", "id": f"src-{n}", "revision": 1 + (n % 4 == 1)})
    for n in range(880, 900):  # captured in another scope
        refs.append({"namespace": NS, "kind": "source_version", "id": f"src-{n}", "revision": 1})
    for n in range(30):  # unknown id or revision
        refs.append({"namespace": NS, "kind": "source_version", "id": f"src-{n}", "revision": 9})
    for n in range(50):  # other kinds
        refs.append({"namespace": NS, "kind": "raw" if n % 2 else "span", "id": f"src-{n}", "revision": 1})
    for n in range(50):  # another namespace
        refs.append({"namespace": "ns-other", "kind": "source_version", "id": f"src-{n}", "revision": 1})
    assert len(refs) == 1000
    return refs


def test_resolve_sources_equals_per_ref(tmp_path) -> None:
    path = tmp_path / "capture.sqlite"
    _seed_capture(path)
    ctx = CaptureContext("actor", NS, SCOPES, None)
    refs = _mixed_refs()
    plain = SQLiteCaptureStore(path)
    expected = {}
    for ref in refs:
        try:
            expected[(ref["namespace"], ref["kind"], ref["id"], ref["revision"])] = plain.resolve_source(ctx, ref)
        except NotFound:
            pass

    statements: list[str] = []

    @contextmanager
    def traced():
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.set_trace_callback(statements.append)
            yield db

    batch = SQLiteCaptureStore(traced).resolve_sources(ctx, tuple(refs))

    assert len(expected) == 850
    assert batch == expected
    selects = [sql for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
    assert len(selects) == 3, selects[:1]
