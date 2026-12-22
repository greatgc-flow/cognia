"""Apply reviewed canonical changes and rebuild their dependent projections."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from itertools import chain
from json import dumps
from threading import Lock
from uuid import uuid4

from cognia.compiler.proposal import ReviewPacket, build_changeset, evaluate_review
from cognia.compiler.wiki import WikiPatch, apply_wiki_patch
from cognia.contracts.ports import RefV1
from cognia.storage.correction import BitemporalStore, CorrectionRecord
from cognia.storage.dependencies import LineageEdge, plan_dirty
from cognia.storage.rebuild import StageOutput, run_dirty_plan


@dataclass(frozen=True)
class CommitReceipt:
    namespace: str
    revision: int
    proposal_digest: str
    owner_id: str
    approved_changes: tuple[object, ...]
    scheduled_refs: tuple[RefV1, ...]


@dataclass(frozen=True)
class CorrectionReceipt:
    record: CorrectionRecord
    proposal_digest: str
    scheduled_refs: tuple[RefV1, ...]


@dataclass(frozen=True)
class WikiEditReceipt:
    page: dict[str, object]
    patch_digest: str
    scheduled_refs: tuple[RefV1, ...]


@dataclass
class _PendingRebuild:
    refs: tuple[RefV1, ...]
    next_stage: int = 0
    running: bool = True


def correction_digest(
    *,
    namespace: str,
    entry_id: str,
    base_rev: int,
    content: str,
    valid_from: str,
    known_from: str,
    valid_to: str | None = None,
    source_refs: tuple[str, ...] = (),
) -> str:
    """Compute the digest for approval of an exact correction."""
    payload = dumps(
        {
            "namespace": namespace,
            "entry_id": entry_id,
            "base_rev": base_rev,
            "content": content,
            "valid_from": valid_from,
            "valid_to": valid_to,
            "known_from": known_from,
            "source_refs": source_refs,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def _plan_rebuild(
    lineage_edges: Iterable[LineageEdge],
    changed_refs: Iterable[RefV1],
    budget: int,
    *,
    namespace: str | None = None,
) -> _PendingRebuild:
    roots = iter(changed_refs)
    first = next(roots, None)
    if first is None:
        return _PendingRebuild(())

    # Wiki pages have no namespace argument, so use the changed roots' scope.
    scope = first["namespace"] if namespace is None else namespace
    # The cursor is consumed within this operation over the same supplied lineage view.
    view_token = uuid4().hex
    page = plan_dirty(
        lineage_edges,
        chain((first,), roots),
        budget=budget,
        visible_refs=lambda refs: (ref for ref in refs if ref["namespace"] == scope),
        view_token=view_token,
    )
    scheduled: list[RefV1] = []

    def schedule(ref: RefV1) -> StageOutput:
        scheduled.append(ref.copy())
        return StageOutput(ref=ref, owner="", edges=())

    run_dirty_plan(
        page,
        next_page=lambda cursor: plan_dirty(budget=budget, cursor=cursor, view_token=view_token),
        completed={},
        run_stage=schedule,
    )
    return _PendingRebuild(tuple(scheduled))


class ChangeCoordinator:
    """Guard in-process authority updates and rebuild over caller-scoped lineage."""

    def __init__(
        self,
        *,
        revisions: Mapping[str, int] | None = None,
        pages: Mapping[str, Mapping[str, object]] | None = None,
        corrections: BitemporalStore | None = None,
    ) -> None:
        self._revisions = dict(revisions or {})
        self._canonical: dict[str, tuple[object, ...]] = {}
        self._pages = {page_id: deepcopy(dict(page)) for page_id, page in (pages or {}).items()}
        self._owners: dict[str, str] = {}
        self._corrections = corrections if corrections is not None else BitemporalStore()
        self._pending_rebuilds: dict[str, _PendingRebuild] = {}
        self._lock = Lock()

    def read_canonical(self, namespace: str) -> tuple[int, tuple[object, ...]]:
        """Read a namespace's revision and approved content under one guard."""
        with self._lock:
            revision = self._revisions.get(namespace, 0)
            return revision, deepcopy(self._canonical.get(namespace, ()))

    def resume_rebuild(
        self,
        digest: str,
        *,
        run_stage: Callable[[RefV1], StageOutput],
    ) -> tuple[RefV1, ...]:
        """Run unfinished stages for a committed operation and return their refs."""
        with self._lock:
            pending = self._pending_rebuilds.get(digest)
            if pending is None:
                return ()
            if pending.running:
                raise ValueError("REBUILD_IN_PROGRESS")
            pending.running = True
        return self._run_rebuild(digest, pending, run_stage)

    def _run_rebuild(
        self,
        digest: str,
        pending: _PendingRebuild,
        run_stage: Callable[[RefV1], StageOutput] | None,
    ) -> tuple[RefV1, ...]:
        remaining = pending.refs[pending.next_stage:]
        try:
            if run_stage is not None:
                for ref in remaining:
                    run_stage(ref.copy())
                    pending.next_stage += 1
            return remaining
        finally:
            with self._lock:
                if pending.next_stage == len(pending.refs):
                    del self._pending_rebuilds[digest]
                else:
                    pending.running = False

    def commit_proposal(
        self,
        packet: ReviewPacket,
        *,
        author_id: str,
        namespace: str,
        expected_revisions: Mapping[str, int],
        approvals: Sequence[Mapping[str, object]],
        parents: Mapping[str, str | None],
        now: datetime,
        canonicalize: Callable[[object], bytes],
        verify: Callable[[str, bytes, bytes], bool],
        lineage_edges: Iterable[LineageEdge] = (),
        changed_refs: Iterable[RefV1] = (),
        dirty_budget: int = 64,
        run_stage: Callable[[RefV1], StageOutput] | None = None,
        changeset_override: Mapping[str, object] | None = None,
        max_approval_ttl_seconds: int | None = None,
    ) -> CommitReceipt:
        changeset = build_changeset(
            packet,
            author_id=author_id,
            namespace=namespace,
            expected_revisions=expected_revisions,
            canonicalize=canonicalize,
        )
        signed_fields = ("author_id", "namespace", "changes", "expected_revisions", "proposal_digest")
        if changeset_override is not None and any(
            changeset_override.get(field) != changeset[field] for field in signed_fields
        ):
            raise ValueError("APPROVAL_MISMATCH")
        decision = evaluate_review(
            changeset if changeset_override is None else changeset_override,
            approvals,
            parents,
            now=now,
            canonicalize=canonicalize,
            verify=verify,
            max_approval_ttl_seconds=max_approval_ttl_seconds,
        )
        if not decision.committed:
            raise ValueError("DISSENT")

        expected = changeset["expected_revisions"]
        digest = decision.proposal_digest
        with self._lock:
            if namespace not in expected or any(
                self._revisions.get(key, 0) != revision for key, revision in expected.items()
            ):
                raise ValueError("REBASE_REQUIRED")
            pending = _plan_rebuild(lineage_edges, changed_refs, dirty_budget, namespace=namespace)
            approved_changes = deepcopy(decision.approved_changes)
            self._canonical[namespace] = self._canonical.get(namespace, ()) + approved_changes
            self._revisions.update({key: revision + 1 for key, revision in expected.items()})
            self._owners[namespace] = author_id
            self._pending_rebuilds[digest] = pending
            revision = self._revisions[namespace]

        return CommitReceipt(
            namespace=namespace,
            revision=revision,
            proposal_digest=digest,
            owner_id=author_id,
            approved_changes=decision.approved_changes,
            scheduled_refs=self._run_rebuild(digest, pending, run_stage),
        )

    def apply_correction(
        self,
        *,
        namespace: str,
        entry_id: str,
        base_rev: int,
        content: str,
        valid_from: str,
        known_from: str,
        valid_to: str | None = None,
        source_refs: tuple[str, ...] = (),
        approval_digest: str,
        expected_digest: str | None = None,
        lineage_edges: Iterable[LineageEdge] = (),
        changed_refs: Iterable[RefV1] = (),
        dirty_budget: int = 64,
        run_stage: Callable[[RefV1], StageOutput] | None = None,
    ) -> CorrectionReceipt:
        digest = correction_digest(
            namespace=namespace,
            entry_id=entry_id,
            base_rev=base_rev,
            content=content,
            valid_from=valid_from,
            valid_to=valid_to,
            known_from=known_from,
            source_refs=source_refs,
        )
        # Legacy callers may also supply their expected digest as a consistency check.
        if approval_digest != digest or expected_digest not in (None, digest):
            raise ValueError("APPROVAL_MISMATCH")
        with self._lock:
            pending = _plan_rebuild(lineage_edges, changed_refs, dirty_budget, namespace=namespace)
            record = self._corrections.apply_correction(
                namespace,
                entry_id,
                base_rev=base_rev,
                content=content,
                valid_from=valid_from,
                valid_to=valid_to,
                known_from=known_from,
                source_refs=source_refs,
            )
            self._pending_rebuilds[digest] = pending
        return CorrectionReceipt(
            record=record,
            proposal_digest=digest,
            scheduled_refs=self._run_rebuild(digest, pending, run_stage),
        )

    def apply_wiki_edit(
        self,
        page_id: str,
        patch: WikiPatch,
        *,
        approved_digest: str,
        lineage_edges: Iterable[LineageEdge] = (),
        changed_refs: Iterable[RefV1] = (),
        dirty_budget: int = 64,
        run_stage: Callable[[RefV1], StageOutput] | None = None,
    ) -> WikiEditReceipt:
        with self._lock:
            current = self._pages[page_id]
            updated = apply_wiki_patch(current, patch, approved_digest=approved_digest)
            updated["revision"] = patch.base_rev + 1
            pending = _plan_rebuild(lineage_edges, changed_refs, dirty_budget)
            page = deepcopy(updated)
            self._pages[page_id] = updated
            self._pending_rebuilds[patch.digest] = pending

        return WikiEditReceipt(
            page=page,
            patch_digest=patch.digest,
            scheduled_refs=self._run_rebuild(patch.digest, pending, run_stage),
        )
