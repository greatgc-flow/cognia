"""Lane ORDER: the ranked path of Publisher.search_pinned (wave 1238, level S)."""

import sqlite3

import pytest

from cognia.storage import publish
from tests.storage.test_publish import CTX, Lab, _claim_publish, inputs, lexical_lab  # noqa: F401


def publish_sources(lab: Lab, parts: dict) -> list[str]:
    """Publish one source per revision (S1, S2, ...) and return the generations in order."""
    writer = lab.open(sources={r: f"S{r}" for r in parts}, parts=parts)
    generations: list[str] = []
    for revision in sorted(parts):
        event, evidence = inputs(revision, source_id=f"S{revision}", parts=parts[revision])
        generations.append(writer.stage(CTX, event, evidence).generation)
        expected = generations[-2] if len(generations) > 1 else None
        assert writer.publish(CTX, event, evidence, expected=expected, lease=_claim_publish(lab.leases, event)).swapped
    return generations


ORDER_PARTS = {
    1: (("s1a", b"alpha beta filler one two\n"), ("s1b", b"alpha beta\n")),
    2: (("s2a", b"alpha beta\n"),),
}
PARTIAL_PARTS = {
    1: (("s1a", b"alpha one\n"), ("s1b", b"filler two\n"), ("s1c", b"filler three\n"), ("s1d", b"filler four\n")),
    2: (("s2a", b"gamma five\n"), ("s2b", b"filler six\n")),
}


def test_ranked_search_orders_across_sources(lexical_lab: Lab) -> None:
    from cognia.storage.publish import Ranking

    generation = publish_sources(lexical_lab, ORDER_PARTS)[-1]
    names = {"S1": ("r", "path", "s1.txt"), "S2": ("r", "path", "s2.txt")}
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, generation) as token:
        found = reader.search_pinned(CTX, token, "alpha beta", rank=Ranking(10, source_order=lambda ref: names[ref["id"]]))

    assert not found.stale
    assert [(hit.unit_id, rank) for _, hit, rank in found.hits] == [("s1b", 1), ("s2a", 2), ("s1a", 3)]
    assert found.partial == 0


def test_ranked_search_stale_when_stats_source_revoked(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.storage.publish import Ranking

    generation = publish_sources(lexical_lab, PARTIAL_PARTS)[-1]
    reader = lexical_lab.open(trusted=False)
    staged, allowed = reader._staged, reader._allowed
    state = {"calls": 0, "revoked": False}

    def watching(root, key):
        state["calls"] += 1
        if state["calls"] == 3:  # the first artifact opened by pass 2 (pass 1 opened two)
            state["revoked"] = True
        return staged(root, key)

    def gated(ctx, refs):
        return not (state["revoked"] and any(ref["id"] == "S1" for ref in refs)) and allowed(ctx, refs)

    monkeypatch.setattr(reader, "_staged", watching)
    monkeypatch.setattr(reader, "_allowed", gated)
    with reader.pin(CTX, generation) as token:
        found = reader.search_pinned(CTX, token, "alpha gamma", rank=Ranking(10))

    assert state["calls"] >= 3, "the partial tier did not run a second pass"
    assert found.stale is True


def test_ranked_search_without_rank_is_unchanged(lexical_lab: Lab) -> None:
    parts = {
        1: tuple((unit, b"watermark\n") for unit in ("a1", "a2", "a3")),
        2: (("b1", b"watermark\n"),),
    }
    first, second = publish_sources(lexical_lab, parts)
    reader = lexical_lab.open(trusted=False)
    with reader.pin(CTX, second) as token:
        plain = reader.search_pinned(CTX, token, "watermark")
        explicit = reader.search_pinned(CTX, token, "watermark", rank=None)

    assert plain == explicit
    by_key: dict[str, list[tuple[str, int]]] = {}
    for key, hit, rank in explicit.hits:
        by_key.setdefault(key, []).append((hit.unit_id, rank))
    assert by_key == {first: [("a1", 1), ("a2", 2), ("a3", 3)], second: [("b1", 1)]}


def test_ranked_path_no_schema_statements(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    from cognia.storage.publish import Ranking

    generation = publish_sources(lexical_lab, PARTIAL_PARTS)[-1]
    reader = lexical_lab.open(trusted=False)
    sqlite_connect = sqlite3.connect
    statements: list[str] = []

    def trace_connect(database, *args, **kwargs):
        db = sqlite_connect(database, *args, **kwargs)
        if str(database).partition("?")[0].endswith(f"/{publish._LEXICAL}"):
            db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(sqlite3, "connect", trace_connect)
    with reader.pin(CTX, generation) as token:
        found = reader.search_pinned(CTX, token, "alpha gamma", rank=Ranking(20))

    assert found.partial == 2, "the partial tier did not run"
    assert statements, "the lexical connection was not observed"
    assert any(sql.lstrip().upper().startswith("SELECT") for sql in statements)
    assert [sql for sql in statements if sql.lstrip().upper().startswith(("CREATE", "ALTER", "DROP"))] == []
