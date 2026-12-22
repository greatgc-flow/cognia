"""C1b gold set: boundary sizes, content size and task refs (F2, DESIGN §5)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.retrieval.canon_padding import (
    CONTENT_TARGET_BYTES,
    CORE_HEADING,
    INDEX_HEADING,
    TASKS,
    block_cost,
    core_text,
    index_text,
    padding_entries,
    padding_export,
)


def _rendered(heading: str, text: str) -> str:
    """Rendered block per DESIGN §4.5, computed independently of block_cost."""
    runs = re.findall(r"`+", text)
    longest = max((len(run) for run in runs), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{heading}\n{fence}\n{text}\n{fence}\n"


def test_f2_cost_counts_bytes() -> None:
    text = "가나다 " * 20  # Korean: 3 UTF-8 bytes per character
    rendered = _rendered("## demo-x", text)
    assert block_cost("## demo-x", text) == len(rendered.encode("utf-8"))
    assert block_cost("## demo-x", text) > len(rendered)


@pytest.mark.parametrize("cost", [5000, 5001])
def test_f2_index_boundary(cost: int) -> None:
    text = index_text(cost)
    assert block_cost(INDEX_HEADING, text) == cost
    assert len(_rendered(INDEX_HEADING, text).encode("utf-8")) == cost


@pytest.mark.parametrize("cost", [3000, 3001])
def test_f2_core_boundary(cost: int) -> None:
    text = core_text(cost)
    assert block_cost(CORE_HEADING, text) == cost
    assert len(_rendered(CORE_HEADING, text).encode("utf-8")) == cost


def test_f2_content_size(tmp_path: Path) -> None:
    content = [e for e in padding_entries() if e["role"] == "content"]
    total = sum(len(e["text"].encode("utf-8")) for e in content)
    assert CONTENT_TARGET_BYTES - 10_000 <= total <= CONTENT_TARGET_BYTES + 10_000
    assert total > 100_000  # more than the task limit, so drops must happen
    assert padding_export(tmp_path).is_file()


def test_f2_tasks_resolve() -> None:
    assert len(TASKS) == 2
    assert {t.outcome for t in TASKS} == {"useful", "wrong"}
    ids = {e["id"] for e in padding_entries()}
    for task in TASKS:
        assert task.required
        assert set(task.required) <= set(task.refs)
        for ref in task.required:
            assert ref.split(":", 1)[0] in ids
