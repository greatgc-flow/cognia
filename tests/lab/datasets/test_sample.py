import json
import random

import pytest

from cognia.contracts.lab import LabError, PinnedRepo
from cognia.lab.datasets.sample import IndexedRow, build_sample

REPO = PinnedRepo(kind="dataset", repo_id="org/data", commit="b" * 40)
ROWS = [{"id": f"r{i}", "q": f"질문 {i}", "p": f"passage {i}", "lab": "pos" if i % 4 == 0 else "neg"} for i in range(40)]
FM = {"query": "q", "passage": "p", "label": "lab"}


def mk(seed=1, rows=ROWS, **kw):
    return build_sample(REPO, "ko", "train", seed, [("ko/train-0.jsonl", rows)], FM, n=10, **kw)


def test_ui21_same_seed_same_digest_changed_seed_new_digest():
    a, b, c = mk(1), mk(1), mk(2)
    assert a.sample_digest == b.sample_digest and a.row_ids == b.row_ids
    assert a.sample_digest != c.sample_digest
    assert len(a.row_ids) == 10 and len(set(a.row_ids)) == 10


@pytest.mark.parametrize("id_column", [None, "id"])
def test_ui21_shuffled_rows_and_shards_preserve_selected_records_and_digest(id_column):
    shards = [("a.jsonl", ROWS[:20]), ("b.jsonl", ROWS[20:])]

    def sample(shuffle):
        sources, records = [], {}
        rng = random.Random(7)
        for path, rows in shards:
            indexed = list(enumerate(rows))
            if shuffle:
                rng.shuffle(indexed)
            inputs = []
            for ordinal, row in indexed:
                if id_column:
                    rid, item = f"id:{row[id_column]}", row
                else:
                    rid, item = f"{path}#{ordinal}", IndexedRow(ordinal, row)
                records[rid] = row["id"]
                inputs.append(item)
            sources.append((path, inputs))
        if shuffle:
            sources.reverse()
        manifest = build_sample(REPO, None, "train", 3, sources, FM, n=10, id_column=id_column)
        return [records[rid] for rid in manifest.row_ids], manifest.sample_digest

    assert sample(False) == sample(True)


def test_ui09_row_id_from_id_column_or_path_index():
    a = mk(1, id_column="id")
    assert all(r.startswith("id:r") for r in a.row_ids)
    b = mk(1)
    assert all(r.startswith("ko/train-0.jsonl#") for r in b.row_ids)


def test_ui09_stratified_by_label_proportional():
    m = mk(5, stratify_by="lab")
    pos = [r for r in m.row_ids if ROWS[int(r.split("#")[1])]["lab"] == "pos"]
    assert len(pos) == 2  # The tied extra seat goes to "neg" before "pos".
    assert len(m.row_ids) == 10
    assert mk(5, stratify_by="lab").sample_digest == m.sample_digest


@pytest.mark.parametrize("first,second", [({"lab": 1}, {"lab": "1"}), ({}, {"lab": None})])
def test_ui09_strata_distinguish_types_and_missing_labels(first, second):
    rows = [{"id": f"r{i}", "q": "q", **label}
            for i, label in enumerate([first, first, second, second])]
    manifest = build_sample(REPO, None, "train", 5, [("a.jsonl", rows)], {"query": "q"},
                            n=2, id_column="id", stratify_by="lab")
    assert len(set(manifest.row_ids) & {"id:r0", "id:r1"}) == 1


def test_ui09_sparse_jsonl_rejects_missing_mapped_field_on_selected_row(tmp_path):
    path = tmp_path / "sparse.jsonl"
    path.write_bytes(b'{"q":"a","p":"b"}\n{"q":"c"}\n')
    rows = [json.loads(line) for line in path.read_bytes().splitlines()]
    with pytest.raises(LabError) as exc:
        build_sample(REPO, None, "train", 1, [(path.name, rows)], {"query": "q", "passage": "p"}, n=2)
    assert exc.value.info.code == "FIELD_MAP_INVALID"


def test_ui09_n_larger_than_population_takes_all():
    m = build_sample(REPO, None, "train", 1, [("a.jsonl", ROWS[:3])], FM, n=99)
    assert len(m.row_ids) == 3 and m.config is None


def test_ui09_field_map_must_reference_existing_columns():
    with pytest.raises(LabError) as e:
        build_sample(REPO, None, "train", 1, [("a.jsonl", ROWS)], {"query": "nope"}, n=3)
    assert e.value.info.code == "FIELD_MAP_INVALID"
    with pytest.raises(LabError):
        build_sample(REPO, None, "train", 1, [("a.jsonl", ROWS)], {}, n=3)
    with pytest.raises(LabError):
        build_sample(REPO, None, "train", 1, [("a.jsonl", ROWS)], {"Bad Role": "q"}, n=3)
    with pytest.raises(LabError):
        mk(1, stratify_by="missing")


def test_ui09_duplicate_ids_and_non_dataset_repo_rejected():
    dup = [{"id": "x", "q": "a", "p": "b", "lab": "l"}] * 2
    with pytest.raises(LabError):
        build_sample(REPO, None, "t", 1, [("a", dup)], FM, n=1, id_column="id")
    with pytest.raises(LabError):
        build_sample(PinnedRepo(kind="model", repo_id="o/m", commit="c" * 40), None, "t", 1, [("a", ROWS)], FM, n=1)
