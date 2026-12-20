"""Apply reviewed canonical changes and rebuild their dependent projections."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from itertools import chain
from threading import Lock
from uuid import uuid4

from cognia.compiler.proposal import ReviewPacket, build_changeset, evaluate_review
from cognia.compiler.wiki import WikiPatch, apply_wiki_patch
from cognia.contracts.ports import RefV1
from cognia.storage.correction import BitemporalStore, CorrectionRecord
from cognia.storage.dependencies import DirtyPlan, LineageEdge, plan_dirty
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


def _plan_rebuild(
    lineage_edges: Iterable[LineageEdge],
    changed_refs: Iterable[RefV1],
    budget: int,
    *,
    namespace: str | None = None,
) -> tuple[DirtyPlan, str] | None:
    roots = iter(changed_refs)
    first = next(roots, None)
    if first is None:
        return None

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
    return page, view_token


def _run_rebuild(
    planned: tuple[DirtyPlan, str] | None,
    budget: int,
    run_stage: Callable[[RefV1], StageOutput] | None,
) -> tuple[RefV1, ...]:
    if planned is None:
        return ()

    page, view_token = planned
    scheduled: list[RefV1] = []

    def schedule(ref: RefV1) -> StageOutput:
        scheduled.append(ref.copy())
        if run_stage is None:
            return StageOutput(ref=ref, owner="", edges=())
        return run_stage(ref)

    run_dirty_plan(
        page,
        next_page=lambda cursor: plan_dirty(budget=budget, cursor=cursor, view_token=view_token),
        completed={},
        run_stage=schedule,
    )
    return tuple(scheduled)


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
        self._pages = {page_id: deepcopy(dict(page)) for page_id, page in (pages or {}).items()}
        self._owners: dict[str, str] = {}
        self._corrections = corrections if corrections is not None else BitemporalStore()
        self._lock = Lock()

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
        )
        if not decision.committed:
            raise ValueError("DISSENT")

        expected = changeset["expected_revisions"]
        with self._lock:
            if any(self._revisions.get(key, 0) != revision for key, revision in expected.items()):
                raise ValueError("REBASE_REQUIRED")
            planned = _plan_rebuild(lineage_edges, changed_refs, dirty_budget, namespace=namespace)
            self._revisions.update({key: revision + 1 for key, revision in expected.items()})
            self._owners[namespace] = author_id
            revision = self._revisions.get(namespace, 0)

        return CommitReceipt(
            namespace=namespace,
            revision=revision,
            proposal_digest=decision.proposal_digest,
            owner_id=author_id,
            approved_changes=decision.approved_changes,
            scheduled_refs=_run_rebuild(planned, dirty_budget, run_stage),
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
        expected_digest: str,
        lineage_edges: Iterable[LineageEdge] = (),
        changed_refs: Iterable[RefV1] = (),
        dirty_budget: int = 64,
        run_stage: Callable[[RefV1], StageOutput] | None = None,
    ) -> CorrectionReceipt:
        if approval_digest != expected_digest:
            raise ValueError("APPROVAL_MISMATCH")
        planned = _plan_rebuild(lineage_edges, changed_refs, dirty_budget, namespace=namespace)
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
        return CorrectionReceipt(
            record=record,
            proposal_digest=approval_digest,
            scheduled_refs=_run_rebuild(planned, dirty_budget, run_stage),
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
            planned = _plan_rebuild(lineage_edges, changed_refs, dirty_budget)
            page = deepcopy(updated)
            self._pages[page_id] = updated

        return WikiEditReceipt(
            page=page,
            patch_digest=patch.digest,
            scheduled_refs=_run_rebuild(planned, dirty_budget, run_stage),
        )
