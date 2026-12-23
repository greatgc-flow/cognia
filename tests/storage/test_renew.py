"""Lane VISBATCH (RENEW): a search renews its pin after each opened source, on both paths (wave 1240)."""

from datetime import timedelta

import pytest

from cognia.storage import publish
from tests.storage.test_publish import CTX, NOW, Lab, lexical_lab  # noqa: F401
from tests.storage.test_visibility_batch import hit_keys, publish_many


def clocked_reader(lab: Lab, monkeypatch: pytest.MonkeyPatch, step: timedelta):
    """A reader whose clock moves by `step` on every opened source; returns (reader, opened keys)."""
    clock = [NOW]
    reader = lab.open(trusted=False, now=lambda: clock[0])
    staged = reader._staged
    opened: list[str] = []

    def slow(root, key):
        opened.append(key)
        clock[0] += step
        return staged(root, key)

    monkeypatch.setattr(reader, "_staged", slow)
    return reader, opened


@pytest.mark.parametrize("path", ["rank", "ranked", "partial"])
def test_long_scan_renews_pin(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 90)
    reader, opened = clocked_reader(lexical_lab, monkeypatch, timedelta(seconds=1))
    rank = None if path == "rank" else publish.Ranking(10 if path == "ranked" else 200)
    query = "needle zzzq" if path == "partial" else "needle"
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, query, rank=rank)

    assert len(opened) * timedelta(seconds=1) > publish._PIN_TTL
    assert found.stale is False
    if path == "partial":
        assert len(opened) >= 2 * len(generations), "the partial tier did not reopen the sources"
    else:
        assert hit_keys(found) == sorted(generations)
        assert found.searched == len(generations)


@pytest.mark.parametrize("path", ["rank", "ranked"])
def test_pin_expired_inside_source_is_stale(lexical_lab: Lab, monkeypatch: pytest.MonkeyPatch, path: str) -> None:
    generations = publish_many(lexical_lab, 3)
    reader, _ = clocked_reader(lexical_lab, monkeypatch, publish._PIN_TTL + timedelta(seconds=1))
    rank = None if path == "rank" else publish.Ranking(10)
    with reader.pin(CTX, generations[-1]) as token:
        found = reader.search_pinned(CTX, token, "needle", rank=rank)

    assert found == publish.PinnedLookup((), (), True)
