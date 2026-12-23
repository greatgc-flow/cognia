"""Offline kb acceptance tests for F18, F6, and N2."""

import json
import logging
from dataclasses import replace

from tests.application import test_semantic_search as semantic
from tests.application.test_semantic_search import (
    _publication_run as _publication_run,
    config as config,
    kb as kb,
    publication_root as publication_root,
)


MEANING_SEARCH = ("search", semantic.PARAPHRASE, "--mode", "meaning")
FOOD_LINE = semantic.NOTES[0]


def test_search_mode_meaning_maps_to_hybrid(config, kb):
    config.semantic_capture_hook = False
    source = semantic.capture(kb, config, "food.txt", [FOOD_LINE])
    assert semantic.embed(config) == semantic.report(embedded=[source["id"]])

    result = semantic.success(kb(MEANING_SEARCH))

    [hit] = result["data"]["hits"]
    assert hit["channel"] == "dense"


def test_embed_command_backfills_and_is_idempotent(config, kb):
    config.semantic = None
    source = semantic.capture(kb, config, "food.txt", [FOOD_LINE])
    config.semantic = semantic.SETTINGS

    first = semantic.success(kb(("embed",)))
    second = semantic.success(kb(("embed",)))

    assert first["data"] == semantic.report(embedded=[source["id"]])
    assert second["data"] == semantic.report(skipped=[source["id"]])


def test_embed_without_semantic_config_fails_cleanly(config, kb):
    config.semantic = None

    for command in (("embed",), ("search", "x", "--mode", "meaning")):
        code, result = kb(command)
        assert (code, result["status"], result["error"]["code"]) == (
            1, "FAILED", "UNSUPPORTED_CAPABILITY",
        )


def test_embed_model_missing_is_unavailable_retryable(config, kb):
    from cognia.testing.semantic import raising_opener

    config.semantic_opener = raising_opener("SEMANTIC_UNPINNED")

    code, result = kb(("embed",))

    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
    assert result["error"]["retryable"] is True


def test_embed_locked_model_file_is_unavailable_not_denied(config, kb):
    def locked(*_args, **_kwargs):
        raise PermissionError(13, "held open by another process")

    config.semantic_opener = locked

    code, result = kb(("embed",))

    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")
    assert result["error"]["retryable"] is True


def test_embed_non_owner_denied(config, kb):
    config.identity = replace(config.identity, role="reader")

    code, result = kb(("embed",))

    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "DENIED")


def test_embed_exit_one_when_remaining(config, kb):
    from cognia.testing.semantic import FakeEmbedder

    config.semantic_capture_hook = False
    sources = {
        semantic.capture(kb, config, "food.txt", [FOOD_LINE])["id"],
        semantic.capture(kb, config, "receipts.txt", [semantic.NOTES[1]])["id"],
    }
    config.use(FakeEmbedder(fail_on_batch=2))

    code, result = kb(("embed",))

    assert (code, result["status"], result["error"]) == (1, "OK", None)
    data = result["data"]
    [embedded] = data["embedded"]
    [failed] = data["failed"]
    assert {embedded, failed["id"]} == sources
    assert data["remaining"] == 1


def test_cli_prints_no_query_or_line_text_to_stderr(config, kb, caplog):
    from cognia.testing.semantic import raising_opener

    caplog.set_level(logging.DEBUG)
    config.semantic_capture_hook = False
    semantic.capture(kb, config, "food.txt", [FOOD_LINE])
    # The shared kb fixture checks stderr and validates the envelope after each command.
    semantic.success(kb(("embed",)))
    semantic.success(kb(MEANING_SEARCH))

    config.semantic_opener = raising_opener("SEMANTIC_UNPINNED")
    code, result = kb(("embed",))
    assert (code, result["status"], result["error"]["code"]) == (1, "FAILED", "UNAVAILABLE")

    for private_text in (semantic.PARAPHRASE, FOOD_LINE):
        assert private_text not in caplog.text
        assert json.dumps(private_text)[1:-1] not in caplog.text
