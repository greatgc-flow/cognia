import json
import sqlite3
import struct
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from cognia.contracts.ports import RefV1
from cognia.runtime.dispatch_identity import execution_task_id
from cognia.storage import publish, semantic_store
from cognia.testing.semantic import DIMENSION
from tests.storage.test_publish import CTX, DEADLINE, NOW, Lab, inputs, lab  # noqa: F401

FP = "ab" * 32
FP16 = FP[:16]
PARTS = (("u1", b"first line\n"), ("u2", b"second line\n"), ("u3", b"third line\n"))
CHANGED = (("u1", b"first line\n"), ("u2", b"changed line\n"), ("u3", b"third line\n"))


def publish_source(publisher, lab: Lab, number: int, source_id: str, expected: str | None,
                   *, parts: tuple[tuple[str, bytes], ...] = PARTS) -> tuple[str, RefV1]:
    _, evidence = inputs(number, source_id=source_id, parts=parts)
    digest = sha256(f"semantic-{source_id}-{number}".encode()).hexdigest()
    request = publish._Publication(digest, number, f"capture-{source_id}", digest, evidence_view=True)
    root = publisher._root(CTX, writer=True)
    publisher._stage(root, CTX, request, evidence)
    lease = lab.leases.claim(
        execution_task_id(CTX.namespace, "publish", request.target, revision=number, input_digest=digest), DEADLINE,
    )
    result = publisher._publish(root, CTX, request, evidence, expected, lease)
    assert result.swapped
    return result.generation, evidence.batch.source


def onehot(index: int) -> list[float]:
    return [1.0 if position == index else 0.0 for position in range(DIMENSION)]


def blob(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def unit_rows(lines) -> list[tuple[str, bytes]]:
    return [(unit_id, blob(onehot(index))) for index, (unit_id, _) in enumerate(lines)]


def targets(publisher, token: str, fp: str = FP):
    return publisher.semantic_targets(CTX, token, fp[:16], fp)


def write_all(publisher, generation: str) -> None:
    with publisher.pin(CTX, generation, view="evidence") as token:
        for target in targets(publisher, token):
            rows = unit_rows(publisher.read_lines(CTX, token, target))
            assert publisher.write_semantic(CTX, token, target, rows) == "written"


def search(publisher, generation: str, *, fp: str = FP, k: int = 3):
    with publisher.pin(CTX, generation, view="evidence") as token:
        return publisher.search_semantic(CTX, token, onehot(1), fp, k)


def folder(lab: Lab, key: str) -> Path:
    return lab.root / publish._PROJECTIONS / key


def sidecar(lab: Lab, key: str) -> Path:
    return folder(lab, key) / f"semantic-{FP16}.sqlite"


def semantic_files(lab: Lab) -> list[Path]:
    return list((lab.root / publish._PROJECTIONS).glob("*/semantic-*"))


def hide_a(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    # Call before lab.open(): the publisher binds visible_refs when it is built.
    monkeypatch.setattr(lab, "visible", lambda ctx, refs: tuple(ref for ref in refs if ref["id"] != "A"))


@pytest.mark.parametrize("backwards", [False, True])
def test_equal_scores_at_the_depth_limit_keep_the_first_files(lab: Lab, backwards: bool) -> None:
    publisher = lab.open()
    generation = None
    for number, name in enumerate("ABCD", 1):
        generation, _ = publish_source(publisher, lab, number, name, generation)
    write_all(publisher, generation)
    names = "DCBA" if backwards else "ABCD"

    with publisher.pin(CTX, generation, view="evidence") as token:
        found = publisher.search_semantic(
            CTX, token, onehot(1), FP, 2, source_order=lambda ref: (str(names.index(ref["id"])),))

    assert [hit.anchor["source"]["id"] for _, hit, _ in found.hits] == list(names[:2])


def test_targets_list_only_visible_verified_artifacts(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    writer = lab.open()
    first, _ = publish_source(writer, lab, 1, "A", None)
    generation, ref_b = publish_source(writer, lab, 2, "B", first)
    hide_a(lab, monkeypatch)
    reader = lab.open()
    lexical = folder(lab, generation) / publish._LEXICAL

    with reader.pin(CTX, generation, view="evidence") as token:
        target, = targets(reader, token)
        assert (target.key, target.source_ref, target.has_valid_sidecar) == (generation, ref_b, False)
        assert target.lexical_hash == sha256(lexical.read_bytes()).hexdigest()
        lexical.write_bytes(b"damaged")
        assert targets(reader, token) == ()


def test_targets_of_many_sources_outlast_one_pin(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [NOW]
    publisher = lab.open(now=lambda: clock[0])
    generation, sources = None, []
    for number, name in enumerate(("one", "two", "three"), 1):
        generation, source = publish_source(publisher, lab, number, name, generation)
        sources.append(source)
    servable = publisher._servable
    checked = []

    def slow(root, key, artifact):
        checked.append(artifact["source"])
        clock[0] += timedelta(seconds=40)
        return servable(root, key, artifact)

    monkeypatch.setattr(publisher, "_servable", slow)
    with publisher.pin(CTX, generation, view="evidence") as token:
        found = targets(publisher, token)
    assert sorted(target.source_ref["id"] for target in found) == sorted(ref["id"] for ref in sources)

    checked.clear()
    with publisher.pin(CTX, generation, view="evidence") as token:
        (only,) = publisher.semantic_targets(CTX, token, FP16, FP, sources[1])
    assert only.source_ref == sources[1] and checked == [sources[1]]


def test_write_then_search_semantic_finds_nearest_unit(lab: Lab) -> None:
    publisher = lab.open()
    generation, _ = publish_source(publisher, lab, 1, "A", None)
    write_all(publisher, generation)

    found = search(publisher, generation)

    key, hit, score = found.hits[0]
    with closing(sqlite3.connect(folder(lab, generation) / publish._LEXICAL)) as db:
        anchor, = db.execute(
            "SELECT anchor FROM lexical_units WHERE generation = ? AND unit_id = 'u2'", (generation,),
        ).fetchone()
    assert (key, hit.unit_id, hit.anchor) == (generation, "u2", json.loads(anchor))
    assert score == pytest.approx(1.0)
    assert (found.absent, found.stale) == ((), False)


def test_hidden_source_file_is_never_opened(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = lab.open()
    only, _ = publish_source(publisher, lab, 1, "B", None)
    write_all(publisher, only)
    alone = search(publisher, only, k=6)  # the store while it holds only the visible source
    both, _ = publish_source(publisher, lab, 2, "A", only)
    write_all(publisher, both)
    hide_a(lab, monkeypatch)
    reader = lab.open()
    opened: list[str] = []

    def spy(real):
        def call(connect, path, *args, **kwargs):
            opened.append(Path(path).parent.name)
            return real(connect, path, *args, **kwargs)
        return call

    monkeypatch.setattr(semantic_store, "read_meta", spy(semantic_store.read_meta))
    monkeypatch.setattr(semantic_store, "read_batches", spy(semantic_store.read_batches))

    found = search(reader, both, k=6)

    assert set(opened) == {only}
    assert alone.hits and found == alone


def test_other_fingerprint_is_absent_not_scored(lab: Lab) -> None:
    publisher = lab.open()
    generation, ref = publish_source(publisher, lab, 1, "A", None)
    write_all(publisher, generation)

    # The second value shares fp16, so the file is found and its full fingerprint must be checked.
    for other in ("ef" * 32, FP16 + "ef" * 24):
        found = search(publisher, generation, fp=other)
        assert (found.hits, found.absent, found.stale) == ((), (ref,), False)


def test_sidecar_does_not_change_published_files(lab: Lab) -> None:
    publisher = lab.open()
    generation, _ = publish_source(publisher, lab, 1, "A", None)

    def published():
        files = [sha256((folder(lab, generation) / name).read_bytes()).hexdigest()
                 for name in (publish._LEXICAL, "wiki.md", "dense.bin")]
        with closing(sqlite3.connect(lab.root / publish._STATE)) as db:
            manifest = db.execute(
                "SELECT * FROM evidence_generation WHERE namespace = ? AND generation = ?",
                (CTX.namespace, generation),
            ).fetchall()
        with publisher.pin(CTX, generation, view="evidence") as token:
            found = publisher.search_pinned(CTX, token, "line")
        return files, manifest, publisher.current(CTX, view="evidence"), found

    before = published()
    assert before[1] and before[3].hits
    write_all(publisher, generation)

    assert published() == before
    assert sidecar(lab, generation).is_file()


def test_recapture_new_key_ignores_old_sidecar(lab: Lab) -> None:
    publisher = lab.open()
    first, _ = publish_source(publisher, lab, 1, "A", None)
    write_all(publisher, first)
    with publisher.pin(CTX, first, view="evidence") as token:
        old, = targets(publisher, token)
    assert old.has_valid_sidecar is True
    second, _ = publish_source(publisher, lab, 2, "A", first, parts=CHANGED)

    with publisher.pin(CTX, second, view="evidence") as token:
        target, = targets(publisher, token)

    assert (target.key, target.has_valid_sidecar) == (second, False)


def test_stale_pin_returns_stale(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    publisher = lab.open()
    generation, _ = publish_source(publisher, lab, 1, "A", None)
    write_all(publisher, generation)
    with publisher.pin(CTX, generation, view="evidence") as token:
        monkeypatch.setattr(publish.Publisher, "_pinned", lambda self, ctx, token: None)
        found = publisher.search_semantic(CTX, token, onehot(1), FP, 3)

    assert (found.stale, found.hits) == (True, ())


def test_chunked_scan_equals_single_scan(lab: Lab, monkeypatch: pytest.MonkeyPatch) -> None:
    parts = tuple((f"u{i:02}", f"line {i}\n".encode()) for i in range(40))
    publisher = lab.open()
    generation, _ = publish_source(publisher, lab, 1, "A", None, parts=parts)

    def vector(index: int) -> list[float]:
        # Ten score levels, four units each, scrambled against the unit order.
        return [1.0, float((index * 7) % 10), *([0.0] * (DIMENSION - 2))]

    with publisher.pin(CTX, generation, view="evidence") as token:
        target, = targets(publisher, token)
        rows = [(unit_id, blob(vector(i))) for i, (unit_id, _) in enumerate(parts)]
        assert publisher.write_semantic(CTX, token, target, rows) == "written"
    real = semantic_store.read_batches
    ordered, sizes = [], []
    for size in (16, 100):
        seen: list[int] = []

        def read(connect, path, chunk=16384, *, root=None, size=size, seen=seen) -> Iterator:
            for batch in real(connect, path, size, root=root):
                seen.append(len(batch))
                yield batch

        monkeypatch.setattr(semantic_store, "read_batches", read)
        ordered.append([hit.unit_id for _, hit, _ in search(publisher, generation, k=25).hits])
        sizes.append(seen)

    expected = sorted(range(40), key=lambda i: (-((i * 7) % 10), i))[:25]
    assert sizes == [[16, 16, 8], [40]]
    assert ordered == [[f"u{i:02}" for i in expected]] * 2


def test_write_semantic_after_ttl_rechecks_and_succeeds(lab: Lab) -> None:
    clock = [NOW]
    publisher = lab.open(now=lambda: clock[0])
    generation, _ = publish_source(publisher, lab, 1, "A", None)
    with publisher.pin(CTX, generation, view="evidence") as token:
        target, = targets(publisher, token)
        lines = publisher.read_lines(CTX, token, target)
    assert lines == (
        ("u1", "first line\nsecond line"),
        ("u2", "first line\nsecond line\nthird line"),
        ("u3", "second line\nthird line"),
    )
    clock[0] += publish._PIN_TTL + timedelta(seconds=1)  # the embedding, with no pin held

    current = publisher.current(CTX, view="evidence")
    with publisher.pin(CTX, current, view="evidence") as token:
        assert publisher.write_semantic(CTX, token, target, unit_rows(lines)) == "written"
        refreshed, = targets(publisher, token)

    assert refreshed.has_valid_sidecar is True
    meta = semantic_store.read_meta(publish._connect, sidecar(lab, generation), root=lab.root)
    assert meta is not None and meta["lexical_hash"] == target.lexical_hash


def test_write_semantic_on_expired_pin_is_unavailable(lab: Lab) -> None:
    clock = [NOW]
    publisher = lab.open(now=lambda: clock[0])
    generation, _ = publish_source(publisher, lab, 1, "A", None)
    with publisher.pin(CTX, generation, view="evidence") as token:
        target, = targets(publisher, token)
        rows = unit_rows(publisher.read_lines(CTX, token, target))
        clock[0] += publish._PIN_TTL + timedelta(seconds=1)
        with pytest.raises(TimeoutError, match="UNAVAILABLE"):
            publisher.write_semantic(CTX, token, target, rows)

    assert semantic_files(lab) == []


def test_read_lines_windows_stay_within_each_published_source(lab: Lab) -> None:
    publisher = lab.open()
    first, ref_a = publish_source(
        publisher, lab, 1, "A", None,
        parts=(("u9", b"A first\r\n"), ("blank", b" \r\n"), ("u1", b"A last\n")),
    )
    generation, ref_b = publish_source(
        publisher, lab, 2, "B", first,
        parts=(("u9", b"B first\n"), ("u1", b"B last\n")),
    )

    with publisher.pin(CTX, generation, view="evidence") as token:
        by_source = {
            target.source_ref["id"]: publisher.read_lines(CTX, token, target)
            for target in targets(publisher, token)
        }

    assert by_source == {
        ref_a["id"]: (("u9", "A first\nA last"), ("u1", "A first\nA last")),
        ref_b["id"]: (("u9", "B first\nB last"), ("u1", "B first\nB last")),
    }


def test_write_semantic_skips_when_lexical_hash_changed(lab: Lab) -> None:
    publisher = lab.open()
    first, _ = publish_source(publisher, lab, 1, "A", None)
    with publisher.pin(CTX, first, view="evidence") as token:
        target, = targets(publisher, token)
        rows = unit_rows(publisher.read_lines(CTX, token, target))
    second, _ = publish_source(publisher, lab, 2, "A", first, parts=CHANGED)

    with publisher.pin(CTX, second, view="evidence") as token:
        assert publisher.write_semantic(CTX, token, target, rows) == "skipped"  # old key is gone
        fresh, = targets(publisher, token)
        altered = replace(fresh, lexical_hash="0" * 64)
        assert publisher.write_semantic(CTX, token, altered, rows) == "skipped"

    assert semantic_files(lab) == []


@pytest.mark.parametrize("width", [DIMENSION - 1, DIMENSION + 1])
def test_write_semantic_refuses_vector_of_wrong_length(lab: Lab, width: int) -> None:
    publisher = lab.open()
    generation, _ = publish_source(publisher, lab, 1, "A", None)
    with publisher.pin(CTX, generation, view="evidence") as token:
        target, = targets(publisher, token)
        rows = unit_rows(publisher.read_lines(CTX, token, target))
        rows[-1] = (rows[-1][0], blob([1.0] * width))
        with pytest.raises(ValueError):
            publisher.write_semantic(CTX, token, target, rows)

    assert semantic_files(lab) == []
