"""Validate workflow graphs and compile deterministic scheduling plans."""

from collections.abc import Mapping, Sequence, Set
from heapq import heapify, heappop, heappush

from cognia.contracts.ports import HandlerSpec, TaskSpec


def compile_plan(
    tasks: Sequence[TaskSpec],
    handlers: Mapping[str, HandlerSpec],
    *,
    origin: str,
    seen: Set[str],
    depth: int,
    max_depth: int,
) -> tuple[str, ...]:
    """Return task IDs in dependency order, breaking ready-task ties by ID."""
    if origin in seen:
        return ()
    if depth > max_depth:
        raise ValueError("DEPTH")

    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("DUPLICATE")
    if any(task.handler not in handlers for task in tasks):
        raise ValueError("UNKNOWN_HANDLER")

    children: dict[str, list[str]] = {task_id: [] for task_id in by_id}
    remaining_parents: dict[str, int] = {}
    # Sorted so the reported defect does not depend on caller order.
    for task in sorted(tasks, key=lambda item: item.id):
        # Each distinct parent can supply one batch.
        parents = dict.fromkeys(task.parents)
        input_type = handlers[task.handler].input_type
        for parent_id in parents:
            parent = by_id.get(parent_id)
            if parent is None:
                raise ValueError("ORPHAN")
            if handlers[parent.handler].output_type != input_type:
                raise ValueError("INVALID_JOIN")
            children[parent_id].append(task.id)
        if len(parents) < task.required_batches:
            raise ValueError("INVALID_JOIN")
        remaining_parents[task.id] = len(parents)

    ready = [task_id for task_id, count in remaining_parents.items() if count == 0]
    heapify(ready)
    plan: list[str] = []
    while ready:
        task_id = heappop(ready)
        plan.append(task_id)
        for child_id in children[task_id]:
            remaining_parents[child_id] -= 1
            if remaining_parents[child_id] == 0:
                heappush(ready, child_id)

    if len(plan) != len(tasks):
        raise ValueError("CYCLE")
    return tuple(plan)
