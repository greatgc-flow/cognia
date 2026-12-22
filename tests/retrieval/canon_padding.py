"""C1b gold set and padding (invented text only, DESIGN §5).

Padding that crosses the index, core and task limits, and two invented tasks
with required refs. Own `block_cost` follows DESIGN §4.5, so this module does
not import Lane B.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.retrieval.canon_fixtures import entry, write_export

INDEX_HEADING = "## @index"
CORE_HEADING = "## @core"
INDEX_LIMIT = 5_000
CORE_TARGET = 3_000
CONTENT_TARGET_BYTES = 240_000
CONTENT_ENTRIES = 100
CONTENT_ROWS = 36
_ROW = "invented padding line for the demo gold set, passage {i:03d}, row {j:02d}\n"


@dataclass(frozen=True)
class Task:
    task_ref: str
    refs: tuple[str, ...]
    required: tuple[str, ...]
    outcome: str  # "useful" or "wrong"


TASKS: tuple[Task, ...] = (
    Task(
        task_ref="demo-task-useful",
        refs=("demo-pad-000", "demo-pad-001:1-2", "demo-pad-002:3,5"),
        required=("demo-pad-000",),
        outcome="useful",
    ),
    Task(
        task_ref="demo-task-wrong",
        refs=("demo-pad-010:3", "demo-pad-011"),
        required=("demo-pad-010:3",),
        outcome="wrong",
    ),
)


def _fence(text: str) -> str:
    runs = re.findall(r"`+", text)
    longest = max((len(run) for run in runs), default=0)
    return "`" * max(3, longest + 1)


def block_cost(heading: str, text: str) -> int:
    """UTF-8 bytes of one rendered block: heading, fence, text, fence (DESIGN §4.5)."""
    fence = _fence(text)
    rendered = f"{heading}\n{fence}\n{text}\n{fence}\n"
    return len(rendered.encode("utf-8"))


def _text_for(heading: str, cost: int) -> str:
    """ASCII text (no backticks, no newline) whose block costs exactly `cost` bytes."""
    overhead = block_cost(heading, "")
    if cost < overhead:
        raise ValueError(f"cost {cost} below block overhead {overhead}")
    return "a" * (cost - overhead)


def index_text(cost: int) -> str:
    """Text whose index block costs exactly `cost` bytes."""
    return _text_for(INDEX_HEADING, cost)


def core_text(cost: int) -> str:
    """Text whose core block costs exactly `cost` bytes."""
    return _text_for(CORE_HEADING, cost)


def _content_text(i: int) -> str:
    return "".join(_ROW.format(i=i, j=j) for j in range(CONTENT_ROWS))


def padding_entries() -> list[dict[str, Any]]:
    """Export entry records: index, core and content padding, plus task targets."""
    index = entry(
        "demo-index",
        index_text(INDEX_LIMIT),
        path="notes/demo-index.md",
        role="entry_index",
    )
    core = entry(
        "demo-core",
        core_text(CORE_TARGET + 1),
        path="notes/demo-core.md",
        role="core_rules",
    )
    content = [
        entry(f"demo-pad-{i:03d}", _content_text(i), role="content")
        for i in range(CONTENT_ENTRIES)
    ]
    return [index, core, *content]


def padding_export(dir: Path) -> Path:
    """Write the padding export (via canon_fixtures.write_export) and return its path."""
    return write_export(dir, padding_entries(), ())
