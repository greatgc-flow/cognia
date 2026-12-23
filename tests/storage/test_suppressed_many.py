"""SUPPRESS/R2: one batched suppression lookup equals the per-ref lookup."""

import random
import sqlite3
from contextlib import closing

from cognia.storage import generation

NAMESPACE = "fixture"


def _lineage(conn: sqlite3.Connection, rng: random.Random) -> list[dict]:
    conn.execute("""CREATE TABLE lineage_edge (namespace TEXT, from_kind TEXT, from_id TEXT, from_rev INTEGER,
                    to_kind TEXT, to_id TEXT, to_rev INTEGER)""")
    conn.execute("CREATE TABLE deny_suppression (namespace TEXT, kind TEXT, ref_id TEXT, event_id TEXT)")
    refs = [{"namespace": NAMESPACE, "kind": "source_version", "id": f"s{i}", "revision": 1 + i % 3}
            for i in range(450)]
    spans = [("span", f"p{j}", 1) for j in range(120)]
    chunks = [("chunk", f"c{k}", 1) for k in range(60)]
    edges = []
    for ref in refs[4:]:
        for span in rng.sample(spans, rng.randint(0, 2)):
            edges.append((ref["kind"], ref["id"], ref["revision"], *span))
    for span in spans:
        for chunk in rng.sample(chunks, rng.randint(0, 2)):
            edges.append((*span, *chunk))
    # Cycles and a foreign namespace must not change the answer.
    edges.append((*chunks[0], *spans[0]))
    # Fixed witnesses: s1 denied at depth 1, s2 at depth 2, s3 only through a foreign edge.
    edges += [("source_version", "s1", 2, "span", "p-deny", 1),
              ("source_version", "s2", 3, "span", "p-mid", 1), ("span", "p-mid", 1, "chunk", "c-deny", 1)]
    conn.executemany("INSERT INTO lineage_edge VALUES (?, ?, ?, ?, ?, ?, ?)",
                     [(NAMESPACE, *edge) for edge in edges])
    conn.execute("INSERT INTO lineage_edge VALUES ('other', 'source_version', 's3', 1, 'span', 'p-deny', 1)")
    denied = [("source_version", "s0"), ("span", "p-deny"), ("chunk", "c-deny")]
    denied += [("source_version", f"s{i}") for i in rng.sample(range(4, 450), 20)]
    denied += [spans[j][:2] for j in rng.sample(range(120), 6)]
    denied += [chunks[k][:2] for k in rng.sample(range(60), 3)]
    conn.executemany("INSERT INTO deny_suppression VALUES (?, ?, ?, 'e1')",
                     [(NAMESPACE, kind, ref_id) for kind, ref_id in denied])
    conn.execute("INSERT INTO deny_suppression VALUES ('other', 'source_version', 's5', 'e2')")
    return refs


def test_suppressed_many_equals_per_ref() -> None:
    for seed in range(5):
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
            refs = _lineage(conn, random.Random(seed))
            expected = {(r["kind"], r["id"], r["revision"]) for r in refs
                        if generation.suppressed(conn, NAMESPACE, r)}
            assert {("source_version", f"s{i}", 1 + i % 3) for i in range(3)} <= expected
            assert ("source_version", "s3", 1) not in expected and len(expected) < len(refs)
            statements: list[str] = []
            conn.set_trace_callback(statements.append)
            assert generation.suppressed_many(conn, NAMESPACE, tuple(refs)) == expected
            conn.set_trace_callback(None)
            assert len(statements) == 3  # ceil(450 / 200)
