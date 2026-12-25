"""Lane ORDER: one ordering across sources, partial tier and marker (wave 1238, level A)."""

import json
from hashlib import sha256

from cognia.application import evidence
from cognia.cli.main import main
from cognia.contracts import cks
from cognia.retrieval.lexical import LexicalIndex
from cognia.storage import catalogue, namespace as namespace_storage
from tests.application.test_evidence import (  # noqa: F401  (fixtures and helpers)
    ServiceConfiguration, _publication_run, config, ingest_args, kb, legacy_capture, legacy_warnings,
    parse_lines, publication_root, success,
)
from tests.storage.test_catalogue import _drop_catalogue


def render(batch, pieces):
    raw = b"".join(bytes.fromhex(piece.decode("ascii")) for piece in pieces)
    tag = sha256(raw).hexdigest()[:8]
    ids = {start: f"{tag}-{start}" for start, _ in parse_lines(raw)}
    return ids, {"wiki.md": b"# Evidence\n" + raw, "dense.bin": b"|".join(pieces)}


def marker(rank):
    return {"code": "CANDIDATE_UNDERFILL", "ref": None,
            "safe_message": f"Hits from rank {rank} on match only part of the query."}


def codes(result):
    return [(w["code"], w["ref"]) for w in result["warnings"]]


def ingest_files(config, kb, files):
    """Write and ingest (name, text) pairs in order; returns {name: source_ref}."""
    refs = {}
    for name, text in files:
        path = config.import_root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        refs[name] = success(kb(ingest_args(name, "k-" + name.replace("/", "-"))), "ACCEPTED")["data"]["source_ref"]
    return refs


def search(kb, query, *extra, mode="fts"):
    return success(kb(("search", query, "--mode", mode, *extra)))


def places(result, refs):
    names = {ref["id"]: name for name, ref in refs.items()}
    return [(names[h["anchors"][0]["source"]["id"]], h["anchors"][0]["start_byte"]) for h in result["data"]["hits"]]


def test_best_lines_first_across_sources(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    files = [(f"{x}.txt", f"alpha beta filler {x} one two three\n") for x in "abc"]
    files.append(("d.txt", "alpha beta\nbeta alpha\nalpha beta one\n"))
    refs = ingest_files(config, kb, files)
    result = search(kb, "alpha beta", "--top-k", "3")
    assert places(result, refs) == [("d.txt", 0), ("d.txt", 11), ("d.txt", 22)]


def test_equal_lines_tie_by_path_then_line(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    refs = ingest_files(config, kb, [("b.txt", "alpha beta\n"), ("a.txt", "alpha beta\nalpha beta\n")])
    result = search(kb, "alpha beta")
    assert places(result, refs) == [("a.txt", 0), ("a.txt", 11), ("b.txt", 0)]


def test_whole_question_returns_partial_marked(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    a = ["오늘 배포 후 서버 점검 결과 정상", "API서버 점검 일정 공유", "디스크 용량 경고 disk alert"]
    b = ["서버 점검", "서버 점검 체크리스트: 디스크, 메모리, 네트워크", "서버점검 미완료"]
    c = ["회의록 정리", "디스크 교체 완료", "메모리 증설 요청"]
    text = lambda lines: "".join(line + "\n" for line in lines)
    refs = ingest_files(config, kb, [
        ("ops/c-misc.txt", text(c)), ("ops/a-log.txt", text(a)), ("ops/b-server.txt", text(b)),
    ])
    result = search(kb, "디스크 교체 일정")
    assert places(result, refs) == [
        ("ops/c-misc.txt", len((c[0] + "\n").encode())), ("ops/a-log.txt", len((a[0] + "\n").encode())),
    ]
    assert result["warnings"][1] == marker(1)
    assert [w for w in result["warnings"] if w["code"] == "CANDIDATE_UNDERFILL"] == [marker(1)]


# Each word is in 3 of 12 lines: a quarter, the most a word may have and still give partial hits.
PARTIAL_CORPUS = "alpha beta\nalpha x1\nalpha x2\nbeta y1\nbeta y2\n" + "".join(f"filler f{n}\n" for n in range(7))


def test_full_hits_before_partial(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    refs = ingest_files(config, kb, [("p.txt", PARTIAL_CORPUS)])
    result = search(kb, "alpha beta")
    found = places(result, refs)
    assert len(found) == 5 and found[0] == ("p.txt", 0)
    assert [h["rank"] for h in result["data"]["hits"]] == [1, 2, 3, 4, 5]
    assert result["warnings"][1] == marker(2)
    assert "RESULT_TRUNCATED" not in [code for code, _ in codes(result)]


def test_partial_truncation_signalled(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    ingest_files(config, kb, [("p.txt", PARTIAL_CORPUS)])
    result = search(kb, "alpha beta", "--top-k", "3")
    assert len(result["data"]["hits"]) == 3
    assert result["warnings"][1] == marker(2)
    assert ("RESULT_TRUNCATED", None) in codes(result)


def test_hidden_source_does_not_change_partial(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    refs = ingest_files(config, kb, [
        ("vis1.txt", "alpha one\nfiller two\nfiller three\nfiller four\n"),
        ("vis2.txt", "gamma five\nfiller six\n"),
        ("hidden.txt", "".join(f"alpha hidden {n}\n" for n in range(20))),
    ])
    config.policy.denied_ref = refs["hidden.txt"]
    result = search(kb, "alpha gamma")
    assert places(result, refs) == [("vis1.txt", 0), ("vis2.txt", 0)]
    assert refs["hidden.txt"]["id"] not in json.dumps(result)


def test_partial_skips_legacy_source_and_keeps_warning(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    # The catalogue must record the file as legacy so its rows stay out of partial counts.
    with legacy_capture(monkeypatch):
        refs = ingest_files(config, kb, [("old.txt", "watermark old\nfiller zero\n")])
    refs.update(ingest_files(config, kb, [
        ("new.txt", "watermark new\nfiller one\nfiller two\nfiller three\n"),
    ]))
    result = search(kb, "watermark zzzq")
    assert places(result, refs) == [("new.txt", 0)]
    assert [w["ref"] for w in legacy_warnings(result)] == [refs["old.txt"]["id"]]


def _fresh_service(layout, monkeypatch):
    """A second, independent service (the body of the `config` fixture)."""
    layout.mkdir()
    service = ServiceConfiguration(layout)
    for directory in (service.service_root, service.import_root, service.registry):
        directory.mkdir()
    (service.import_root / ".cognia-root").write_bytes(b"synthetic E2 import root\n")
    monkeypatch.setattr(namespace_storage, "_REGISTRY", service.registry)
    monkeypatch.setattr(evidence, "load_local_config", service.load, raising=False)
    monkeypatch.setattr(service, "render", render)
    return service


def test_order_same_across_two_builds(config, kb, capsys, publication_root, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    names = [f"s{n:02d}.txt" for n in range(1, 13)]
    body = {name: f"alpha beta {name[:3]}\n" for name in names}
    expected = [(name, 0) for name in names[:5]]

    refs = ingest_files(config, kb, [(name, body[name]) for name in reversed(names)])
    first = places(search(kb, "alpha beta", "--top-k", "5"), refs)

    service = _fresh_service(publication_root / "build-2", monkeypatch)

    def invoke(command):
        code = main(service.argv(command))
        output = capsys.readouterr()
        assert output.err == ""
        result = json.loads(output.out)
        cks.validate("envelope.result", result)
        return code, result

    refs2 = {}
    for name in names:
        (service.import_root / name).write_bytes(body[name].encode())
        refs2[name] = success(invoke(ingest_args(name, "k-" + name)), "ACCEPTED")["data"]["source_ref"]
    second = places(success(invoke(("search", "alpha beta", "--mode", "fts", "--top-k", "5"))), refs2)
    assert (first, second) == (expected, expected)


def test_order_survives_rebuild(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    (config.import_root / "a.txt").write_bytes(b"alpha beta a\nalpha beta aa\n")
    (config.import_root / "b.txt").write_bytes(b"alpha beta b\n")
    with legacy_capture(monkeypatch):
        success(kb(ingest_args("a.txt", "k-a-0")), "ACCEPTED")
    success(kb(ingest_args("b.txt", "k-b-0")), "ACCEPTED")
    before = [h["unit_id"] for h in search(kb, "alpha beta")["data"]["hits"]]
    success(kb(ingest_args("a.txt", "k-a-1")), "ACCEPTED")
    after = [h["unit_id"] for h in search(kb, "alpha beta")["data"]["hits"]]
    assert len(before) == 3 and after == before
    assert before[2].endswith("-0") and before[:2] != before[2:]


def test_common_word_alone_returns_nothing(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    ingest_files(config, kb, [("c.txt", "alpha one\nalpha two\nalpha three\nfiller four\nfiller five\n")])
    result = search(kb, "alpha zzzq")
    assert result["data"]["hits"] == []
    assert "CANDIDATE_UNDERFILL" not in [code for code, _ in codes(result)]


def test_part_in_forty_percent_gives_no_partial(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    lines = [f"alpha w{n}" for n in range(4)] + [f"filler g{n}" for n in range(6)]
    ingest_files(config, kb, [("c.txt", "".join(line + "\n" for line in lines))])
    result = search(kb, "alpha zzzq")
    assert result["data"]["hits"] == []
    assert "CANDIDATE_UNDERFILL" not in [code for code, _ in codes(result)]


def test_exact_mode_ignores_partial(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    ingest_files(config, kb, [("e.txt", "alpha x\nbeta y\nfiller a\nfiller b\n")])
    result = search(kb, "alpha beta", mode="exact")
    assert result["data"]["hits"] == []
    assert "CANDIDATE_UNDERFILL" not in [code for code, _ in codes(result)]


def test_full_tier_filled_runs_no_count_query(config, kb, monkeypatch):
    monkeypatch.setattr(config, "render", render)
    ingest_files(config, kb, [("f.txt", "alpha beta\nbeta alpha\nalpha beta one\nfiller a\nfiller b\nfiller c\n")])
    cat_calls, file_calls = [], []
    real_cat_counts = catalogue.partial_part_counts
    real_file_counts = LexicalIndex.part_counts

    def spy_cat(db, eligible, clauses, on_batch=None):
        cat_calls.append(tuple(clauses))
        return real_cat_counts(db, eligible, clauses, on_batch=on_batch)

    def spy_file(self, generation, parts):
        file_calls.append(tuple(parts))
        return real_file_counts(self, generation, parts)

    monkeypatch.setattr(catalogue, "partial_part_counts", spy_cat)
    monkeypatch.setattr(LexicalIndex, "part_counts", spy_file)

    assert len(search(kb, "alpha beta", "--top-k", "3")["data"]["hits"]) == 3
    assert cat_calls == [] and file_calls == []
    # Contrast: with free slots left, the intact catalogue path counts parts.
    search(kb, "alpha beta", "--top-k", "5")
    assert cat_calls and file_calls == [], (cat_calls, file_calls)

    # With the catalogue disabled, full still skips counts and underfill calls the file counter.
    _drop_catalogue(config.import_root)
    cat_calls.clear()
    assert len(search(kb, "alpha beta", "--top-k", "3")["data"]["hits"]) == 3
    assert cat_calls == [] and file_calls == []
    search(kb, "alpha beta", "--top-k", "5")
    assert file_calls and cat_calls == [], (cat_calls, file_calls)
