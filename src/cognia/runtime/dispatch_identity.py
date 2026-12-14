"""Deterministic scheduler execution identities separated from business identities."""

import hashlib
import json
import re
from dataclasses import dataclass

from cognia.contracts.ports import TaskSpec


_STAGE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_BOUND_STAGES = frozenset({"commit", "publish", "repair"})


def _validate_identity(
    namespace: str,
    stage: str,
    target: str,
    revision: int | None,
    input_digest: str,
) -> None:
    if not isinstance(namespace, str) or not namespace:
        raise ValueError("Execution identity requires a non-empty namespace.")
    if not isinstance(stage, str) or not _STAGE_RE.fullmatch(stage):
        raise ValueError("Execution identity requires a valid stage name.")
    if not isinstance(target, str) or not target:
        raise ValueError("Execution identity requires a non-empty target.")
    if revision is not None and (type(revision) is not int or revision < 0):
        raise ValueError("Execution identity revision must be a non-negative integer.")
    if not isinstance(input_digest, str):
        raise ValueError("Execution identity input_digest must be a string.")
    if revision is None and not input_digest:
        raise ValueError("Execution identity requires a revision or input_digest.")


@dataclass(frozen=True)
class ExecutionIdentity:
    """Execution-scoped scheduler identity bound to namespace, stage, target and revision/digest."""

    namespace: str
    stage: str
    target: str
    revision: int | None = None
    input_digest: str = ""

    def __post_init__(self) -> None:
        _validate_identity(self.namespace, self.stage, self.target, self.revision, self.input_digest)

    def task_id(self) -> str:
        return execution_task_id(
            self.namespace,
            self.stage,
            self.target,
            revision=self.revision,
            input_digest=self.input_digest,
        )


def execution_task_id(
    namespace: str,
    stage: str,
    target: str,
    *,
    revision: int | None = None,
    input_digest: str = "",
) -> str:
    """Return a deterministic, collision-free scheduler task ID."""
    _validate_identity(namespace, stage, target, revision, input_digest)
    payload = json.dumps(
        {
            "v": 1,
            "namespace": namespace,
            "stage": stage,
            "target": target,
            "revision": revision,
            "input_digest": input_digest,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(payload).hexdigest()
    return f"exec:v1:{stage}:{digest}"


def bind_task(
    identity: ExecutionIdentity,
    handler: str,
    parents: tuple[str, ...] = (),
    required_batches: int = 1,
) -> TaskSpec:
    """Build a TaskSpec whose scheduler id is bound to the given execution identity."""
    return TaskSpec(identity.task_id(), handler, parents, required_batches)


def validate_task_identity(task: TaskSpec, identity: ExecutionIdentity | None) -> None:
    """Check both named stage handlers and bound IDs routed to generic handlers."""
    if identity is None:
        if task.handler in _BOUND_STAGES or any(
            task.id.startswith(f"exec:v1:{stage}:") for stage in _BOUND_STAGES
        ):
            raise ValueError("INVALID_IDENTITY")
        return
    if (
        not isinstance(identity, ExecutionIdentity)
        or (task.handler in _BOUND_STAGES and identity.stage != task.handler)
        or identity.task_id() != task.id
    ):
        raise ValueError("INVALID_IDENTITY")
