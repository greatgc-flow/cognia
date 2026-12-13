from collections.abc import Sequence

import pytest

from cognia.contracts.ports import HandlerSpec, TaskSpec


def _compile(
    tasks: Sequence[TaskSpec],
    *,
    seen: frozenset[str] = frozenset(),
    depth: int = 0,
    max_depth: int = 2,
) -> tuple[str, ...]:
    from cognia.runtime.workflow import compile_plan

    handlers = {
        "batch": HandlerSpec(input_type="Batch", output_type="Batch"),
        "receipt": HandlerSpec(input_type="Batch", output_type="Receipt"),
    }
    return compile_plan(
        tasks, handlers, origin="capture-1", seen=seen, depth=depth, max_depth=max_depth
    )


def test_mfx31_cycle():
    tasks = (
        TaskSpec("A", "batch", ("B",), 1),
        TaskSpec("B", "batch", ("A",), 1),
    )
    queue: list[str] = []

    with pytest.raises(ValueError) as exc:
        queue.extend(_compile(tasks))

    assert (exc.value.args[0], queue) == ("CYCLE", [])


def test_workflow_self():
    with pytest.raises(ValueError) as exc:
        _compile((TaskSpec("A", "batch", ("A",), 1),))

    assert exc.value.args[0] == "CYCLE"


def test_x38_origin():
    tasks = (TaskSpec("A", "batch", (), 0),)
    queue: list[str] = []
    queue.extend(_compile(tasks))
    first_submission = tuple(queue)
    queue.extend(_compile(tasks, seen=frozenset({"capture-1"})))

    assert (first_submission, tuple(queue)) == (("A",), ("A",))


def test_x38_depth():
    with pytest.raises(ValueError) as exc:
        _compile((TaskSpec("A", "batch", (), 0),), depth=3, max_depth=2)

    assert exc.value.args[0] == "DEPTH"


def test_workflow_duplicate():
    task = TaskSpec("A", "batch", (), 0)

    with pytest.raises(ValueError) as exc:
        _compile((task, task))

    assert exc.value.args[0] == "DUPLICATE"


def test_workflow_unknown():
    with pytest.raises(ValueError) as exc:
        _compile((TaskSpec("A", "unregistered", (), 0),))

    assert exc.value.args[0] == "UNKNOWN_HANDLER"


def test_workflow_orphan():
    with pytest.raises(ValueError) as exc:
        _compile((TaskSpec("A", "batch", ("missing",), 1),))

    assert exc.value.args[0] == "ORPHAN"


def test_workflow_join():
    tasks = (
        TaskSpec("A", "batch", (), 0),
        TaskSpec("B", "receipt", (), 0),
        TaskSpec("C", "batch", ("A", "B"), 2),
    )

    with pytest.raises(ValueError) as exc:
        _compile(tasks)

    assert exc.value.args[0] == "INVALID_JOIN"


def test_workflow_order():
    a = TaskSpec("A", "batch", (), 0)
    b = TaskSpec("B", "batch", ("A",), 1)
    c = TaskSpec("C", "batch", (), 0)
    d = TaskSpec("D", "batch", ("B", "C"), 2)
    expected = ("A", "B", "C", "D")

    assert (_compile((d, c, b, a)), _compile((c, a, d, b))) == (expected, expected)


def test_workflow_required():
    tasks = (
        TaskSpec("A", "batch", (), 0),
        TaskSpec("B", "batch", ("A",), 2),
    )

    with pytest.raises(ValueError) as exc:
        _compile(tasks)

    assert exc.value.args[0] == "INVALID_JOIN"


def test_x38_depth_at_limit():
    assert _compile((TaskSpec("A", "batch", (), 0),), depth=2, max_depth=2) == ("A",)
