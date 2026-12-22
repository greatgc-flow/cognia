"""T-A5..T-A8: the startup sweep obeys the cleanup rule (wave-1228 RQ-A5)."""
import os
import time

import pytest

from cognia.lab.artifacts.store import BlobStore

D1 = "a" * 64
D2 = "b" * 64
HOUR = 3600.0


@pytest.fixture
def store(tmp_path):
    return BlobStore(tmp_path / "data")


def plant(root, *parts, data=b"x"):
    path = root.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def age_tree(top, seconds):
    stamp = time.time() - seconds
    for current, dirs, files in os.walk(top, topdown=False):
        for name in (*files, *dirs):
            os.utime(os.path.join(current, name), (stamp, stamp))
    os.utime(top, (stamp, stamp))


def sweep(store, *, max_age=0.0, keep=frozenset()):
    return store.sweep_staging(now=time.time(), max_age=max_age, keep=frozenset(keep))


def test_ta5_sweep_deletes_only_parts_and_leaves_everything_else(store):
    root = store.root
    part = plant(root, "staging", "k", D1, "x.part")
    notes = plant(root, "staging", "k", "notes.txt", data=b"mine")
    blob = plant(root, "blobs", "b", "data", data=b"blob-bytes")
    art = plant(root, "artifacts", "view", "m.gguf", data=b"view-bytes")
    pin = plant(root, "pins", "p.json", data=b"{}")
    stray = plant(root, "staging", "stray.txt", data=b"stray")

    sweep(store, max_age=0.0)

    assert not part.exists()
    assert notes.read_bytes() == b"mine"
    assert (root / "staging" / "k").is_dir()  # not empty, so it stays
    assert blob.read_bytes() == b"blob-bytes"
    assert art.read_bytes() == b"view-bytes"
    assert pin.read_bytes() == b"{}"
    assert stray.read_bytes() == b"stray"


def test_ta5_sweep_removes_lease_and_empty_dirs(store):
    root = store.root
    plant(root, "staging", "job1", D1, "x.part")
    with store.job_lock("job1"):
        pass  # leaves lease.sqlite3 behind
    assert any((root / "staging" / "job1").glob("lease.sqlite3*"))

    removed = sweep(store)

    assert removed == ["job1"]
    assert not (root / "staging" / "job1").exists()


def test_ta6_links_and_reparse_points_are_never_followed(store, tmp_path):
    root = store.root
    outside = tmp_path / "outside"
    victim = plant(outside, D1, "x.part", data=b"precious")
    (root / "staging").mkdir(parents=True, exist_ok=True)
    link = root / "staging" / "lnk"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")

    sweep(store)

    assert victim.read_bytes() == b"precious"
    assert os.path.lexists(link)


def test_ta6_comparison_lock_directory_is_kept(store):
    part = plant(store.root, "staging", "qw2-comparison", D1, "x.part")

    sweep(store)

    assert part.exists()


def test_ta7_held_lock_keep_set_and_ttl(store):
    root = store.root
    held = plant(root, "staging", "held", D1, "x.part")
    kept = plant(root, "staging", "kept", D1, "x.part")
    stale = plant(root, "staging", D1, D1, "x.part")
    fresh = plant(root, "staging", D2, D2, "x.part")
    age_tree(root / "staging" / D1, 2 * HOUR)

    with store.job_lock("held"):
        removed = sweep(store, max_age=HOUR, keep={"kept"})

    assert held.exists() and kept.exists()
    assert not stale.exists()
    assert fresh.exists()
    assert D1 in removed and D2 not in removed and "held" not in removed and "kept" not in removed


def test_ta7_keep_protects_even_an_expired_resumable_key(store):
    part = plant(store.root, "staging", D1, D1, "x.part")
    age_tree(store.root / "staging" / D1, 100 * HOUR)

    assert sweep(store, max_age=HOUR, keep={D1}) == []
    assert part.exists()


def test_ta8_legacy_layout_is_removed_even_when_fresh(store):
    root = store.root
    legacy = plant(root, "staging", "job-123", D1, "x.part")  # key is a job id, not the digest
    resumable = plant(root, "staging", D2, D2, "x.part")      # key == digest, fresh

    removed = sweep(store, max_age=100 * HOUR)

    assert not legacy.exists()
    assert "job-123" in removed
    assert resumable.exists()


def test_sweep_ignores_unknown_entries_and_never_raises(store):
    root = store.root
    assert sweep(store) == []  # no staging dir at all
    plant(root, "staging", "bad key!", "x.part")
    plant(root, "staging", "k", D1, "x.part")

    assert sweep(store) == ["k"]
    assert (root / "staging" / "bad key!" / "x.part").exists()


def test_discard_staging_removes_only_parts_lease_and_tree_of_one_key(store):
    root = store.root
    plant(root, "staging", D1, D1, "x.part")
    other = plant(root, "staging", D2, D2, "x.part")
    with store.job_lock(D1):
        pass

    assert store.discard_staging(D1) is True
    assert not (root / "staging" / D1).exists()
    assert other.exists()
    assert store.discard_staging(D1) is False  # already gone


def test_discard_staging_keeps_foreign_files_and_skips_busy_keys(store):
    root = store.root
    mine = plant(root, "staging", D1, "notes.txt", data=b"mine")
    plant(root, "staging", D1, D1, "x.part")
    held = plant(root, "staging", D2, D2, "y.part")

    store.discard_staging(D1)
    assert mine.read_bytes() == b"mine"
    assert not (root / "staging" / D1 / D1).exists()

    with store.job_lock(D2):
        assert store.discard_staging(D2) is False
    assert held.exists()
