import pytest

from cognia.application.benchmark_updates import count_updates


def test_mfx11_counter():
    source_ids = range(1, 101)
    changed_ids = {42}
    report = count_updates(source_ids, changed_ids, [42], [42])

    assert report == {
        "source_count": 100,
        "changed_count": 1,
        "changed_fraction": 0.01,
        "parse_calls": 1,
        "embedding_calls": 1,
        "unrelated_parse_calls": 0,
        "unrelated_embedding_calls": 0,
    }


def test_mfx11_unrelated():
    source_ids = range(1, 101)
    changed_ids = {42}
    report = count_updates(source_ids, changed_ids, [42, 7, 7], [42, 8])

    assert report == {
        "source_count": 100,
        "changed_count": 1,
        "changed_fraction": 0.01,
        "parse_calls": 3,
        "embedding_calls": 2,
        "unrelated_parse_calls": 2,
        "unrelated_embedding_calls": 1,
    }


def test_mfx11_no_sources_not_measured():
    report = count_updates((), (), (), ())

    assert report["changed_fraction"] is None
    assert report["source_count"] == 0


def test_mfx11_changed_outside_sources_rejected():
    with pytest.raises(ValueError, match="^changed ids not in sources$"):
        count_updates([1], [2], [], [])
