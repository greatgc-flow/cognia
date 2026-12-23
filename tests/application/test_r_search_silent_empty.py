"""A damaged carried generation never empties a search that still reports OK and complete (M2)."""

from cognia.storage import publish
from tests.application.test_evidence import (  # noqa: F401  (fixtures)
    _publication_run, config, ingest_args, kb, publication_root, success,
)

A_RAW = b"alpha only line\n"
B_RAW = b"bravo only line\n"


def _render(batch, pieces):
    raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
    ids = {0: "unit-" + raw.split()[0].decode()}
    return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}


def test_damaged_carried_generation_is_not_reported_as_complete_empty(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", _render)
    (config.import_root / "a.txt").write_bytes(A_RAW)
    (config.import_root / "b.txt").write_bytes(B_RAW)
    success(kb(ingest_args("a.txt", "a")), "ACCEPTED")
    success(kb(ingest_args("b.txt", "b")), "ACCEPTED")

    before = success(kb(("search", "bravo", "--mode", "fts")))["data"]
    assert [hit["unit_id"] for hit in before["hits"]] == ["unit-bravo"]  # harness sanity

    generations = config.rows(
        "SELECT generation FROM evidence_generation ORDER BY event_id", database="publication.sqlite"
    )
    carried = generations[0][0]  # A's generation, carried by B's current generation
    wiki = config.import_root / "projections" / carried / "wiki.md"
    wiki.write_bytes(wiki.read_bytes() + b"x")  # partial restore / AV / manual edit

    code, result = kb(("search", "bravo", "--mode", "fts"))
    data = result["data"] or {}
    hits = [hit["unit_id"] for hit in data.get("hits", [])]
    coverage = data.get("coverage", {})
    # Acceptable: B still served, or the gap is declared (non-OK status or a missing partition).
    assert hits == ["unit-bravo"] or result["status"] != "OK" or coverage.get("missing"), result


def _two_sources(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", _render)
    (config.import_root / "a.txt").write_bytes(A_RAW)
    (config.import_root / "b.txt").write_bytes(B_RAW)
    first = success(kb(ingest_args("a.txt", "a")), "ACCEPTED")["data"]["source_ref"]["id"]
    success(kb(ingest_args("b.txt", "b")), "ACCEPTED")
    return first


def test_damaged_lexical_index_drops_only_its_source_and_says_so(config, kb, monkeypatch):
    a_source = _two_sources(config, kb, monkeypatch)
    generations = config.rows(
        "SELECT generation FROM evidence_generation ORDER BY event_id", database="publication.sqlite"
    )
    lexical = config.import_root / "projections" / generations[0][0] / "lexical.sqlite"
    lexical.write_bytes(b"x" * lexical.stat().st_size)

    result = success(kb(("search", "bravo", "--mode", "fts")), "PARTIAL")
    data = result["data"]

    assert [hit["unit_id"] for hit in data["hits"]] == ["unit-bravo"]
    assert "evidence:source:" + a_source in data["coverage"]["missing"]


def test_search_hashes_only_the_sources_of_the_hits_it_returns(config, kb, monkeypatch):
    _two_sources(config, kb, monkeypatch)
    real = publish._hash_served
    hashed = []

    def hash_served(file, digest):
        hashed.append(file)
        return real(file, digest)

    monkeypatch.setattr(publish, "_hash_served", hash_served)
    data = success(kb(("search", "only", "--mode", "fts", "--top-k", "1")))["data"]

    assert len(data["hits"]) == 1 and len(hashed) == 1
