import json
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from unittest.mock import Mock, call

import pytest

from cognia.application.changes import ChangeCoordinator
from cognia.compiler.atoms import Atom, CoverageGap, Proposal
from cognia.compiler.compare import ComparisonResult
from cognia.compiler.proposal import Changeset, ReviewPacket, audit_proposal, build_changeset
from cognia.compiler.wiki import build_wiki_patch
from cognia.contracts.ports import RefV1
from cognia.domain.anchors import make_anchor
from cognia.storage.correction import BitemporalStore
from cognia.storage.dependencies import LineageEdge
from cognia.storage.rebuild import StageOutput


NAMESPACE = "operations"
REVIEWER = "independent-reviewer"
NOW = datetime(2026, 4, 15, tzinfo=UTC)
TEST_SIGNATURE = b"independent-review-fixture"


def _canonicalize(payload: object) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _verify(signer: str, digest: bytes, signature: bytes) -> bool:
    return signer == REVIEWER and len(digest) == 32 and signature == TEST_SIGNATURE


def _ref(kind: str, ref_id: str) -> RefV1:
    return {"namespace": NAMESPACE, "kind": kind, "id": ref_id, "revision": 1}


def _packet(*, blocked: bool = False) -> ReviewPacket:
    raw = b"Escalate unless emergency"
    anchor = make_anchor(_ref("source_version", "source-a"), raw, 0, len(raw), "1" * 64)
    atom = Atom(
        action="escalate",
        scope="operations",
        polarity="positive",
        modality="obligation",
        evidence=anchor,
    )
    gaps = (CoverageGap("omitted_exception", "unless emergency", anchor),) if blocked else ()
    if not blocked:
        atom = replace(atom, exceptions=("emergency",))
    comparison = ComparisonResult(
        relations={},
        corroborating_origin_ids=(),
        pending_entity_ids={},
        uncompared_reasons={},
        status="complete",
        pending_reason=None,
    )
    return audit_proposal(Proposal((atom,), gaps), comparison)


def _changeset(packet: ReviewPacket, author_id: str, base_rev: int) -> Changeset:
    return build_changeset(
        packet,
        author_id=author_id,
        namespace=NAMESPACE,
        expected_revisions={NAMESPACE: base_rev},
        canonicalize=_canonicalize,
    )


def _approval(changeset: Changeset) -> Mapping[str, object]:
    return {
        "proposal_digest": changeset["proposal_digest"],
        "reviewer_id": REVIEWER,
        "policy_epoch": 1,
        "decision": "APPROVE",
        "expires_at": "2026-04-16T00:00:00Z",
        "signature": TEST_SIGNATURE,
    }


def test_mfx09_commit() -> None:
    coordinator = ChangeCoordinator()
    packet = _packet(blocked=True)
    assert packet.status == "blocked"
    run_stage = Mock(spec=StageOutput)

    with pytest.raises(ValueError, match="^NOT_ELIGIBLE$"):
        coordinator.commit_proposal(
            packet,
            author_id="proposer-a",
            namespace=NAMESPACE,
            expected_revisions={NAMESPACE: 0},
            approvals=(),
            parents={},
            now=NOW,
            canonicalize=_canonicalize,
            verify=_verify,
            max_approval_ttl_seconds=None,
            changed_refs=(_ref("source_version", "source-a"),),
            run_stage=run_stage,
        )

    assert coordinator._revisions == {}
    assert coordinator._owners == {}
    run_stage.assert_not_called()


def test_commit_proposal_enforces_ttl_cap() -> None:
    coordinator = ChangeCoordinator(revisions={NAMESPACE: 1})
    packet = _packet()
    changeset = _changeset(packet, "proposer-a", 1)
    options = dict(
        author_id="proposer-a", namespace=NAMESPACE, expected_revisions={NAMESPACE: 1},
        parents={}, now=NOW, canonicalize=_canonicalize, max_approval_ttl_seconds=86400,
    )

    def commit(issued_at: str) -> None:
        payload = {**_approval(changeset), "issued_at": issued_at}
        del payload["signature"]
        signed_digest = sha256(b"cognia.approval.v2\n" + _canonicalize(payload)).digest()

        def verify(signer: str, digest: bytes, signature: bytes) -> bool:
            return signer == REVIEWER and digest == signed_digest and signature == TEST_SIGNATURE

        coordinator.commit_proposal(
            packet, approvals=({**payload, "signature": TEST_SIGNATURE},), verify=verify, **options,
        )

    before = coordinator.read_canonical(NAMESPACE)
    without_cap = {key: value for key, value in options.items() if key != "max_approval_ttl_seconds"}
    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        coordinator.commit_proposal(packet, approvals=(), verify=_verify, **without_cap)
    with pytest.raises(ValueError, match="^APPROVAL_TTL_EXCEEDED$"):
        commit("2026-04-14T00:00:00Z")
    assert coordinator.read_canonical(NAMESPACE) == before

    commit("2026-04-15T00:00:00Z")
    revision, changes = coordinator.read_canonical(NAMESPACE)
    assert (revision, changes) == (2, tuple(changeset["changes"]))


def test_mfx10_binding() -> None:
    coordinator = ChangeCoordinator()
    packet = _packet()
    approved = _changeset(packet, "proposer-a", 0)
    edited_packet = replace(packet, atoms=(replace(packet.atoms[0], action="notify"),))
    edited = _changeset(edited_packet, "proposer-a", 0)
    tampered = {**approved, "changes": edited["changes"]}

    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        coordinator.commit_proposal(
            packet,
            author_id="proposer-a",
            namespace=NAMESPACE,
            expected_revisions={NAMESPACE: 0},
            approvals=(_approval(approved),),
            parents={},
            now=NOW,
            canonicalize=_canonicalize,
            verify=_verify,
            max_approval_ttl_seconds=None,
            changeset_override=tampered,
        )

    assert coordinator._revisions == {}
    assert coordinator._owners == {}


def test_mfx11_dirty() -> None:
    coordinator = ChangeCoordinator(revisions={NAMESPACE: 1})
    packet = _packet()
    approved = _changeset(packet, "proposer-a", 1)
    source_a = _ref("source_version", "source-a")
    span_a = _ref("span", "span-a")
    index_a = _ref("index_unit", "index-a")
    source_b = _ref("source_version", "source-b")
    span_b = _ref("span", "span-b")
    index_b = _ref("index_unit", "index-b")
    edges: tuple[LineageEdge, ...] = (
        {"from_ref": index_b, "to_ref": span_b, "relation": "indexes"},
        {"from_ref": index_a, "to_ref": span_a, "relation": "indexes"},
        {"from_ref": span_b, "to_ref": source_b, "relation": "parsed_from"},
        {"from_ref": span_a, "to_ref": source_a, "relation": "parsed_from"},
    )
    run_stage = Mock(return_value=Mock(spec=StageOutput))

    receipt = coordinator.commit_proposal(
        packet,
        author_id="proposer-a",
        namespace=NAMESPACE,
        expected_revisions={NAMESPACE: 1},
        approvals=(_approval(approved),),
        parents={},
        now=NOW,
        canonicalize=_canonicalize,
        verify=_verify,
        max_approval_ttl_seconds=None,
        lineage_edges=iter(edges),
        changed_refs=iter((source_a,)),
        dirty_budget=1,
        run_stage=run_stage,
    )

    assert receipt.scheduled_refs == (source_a, span_a, index_a)
    assert run_stage.call_args_list == [call(source_a), call(span_a), call(index_a)]


def test_mfx12_submit_reads_approved_canonical_content_at_new_revision() -> None:
    coordinator = ChangeCoordinator(revisions={NAMESPACE: 1})
    packet = _packet()
    first = _changeset(packet, "proposer-a", 1)
    competing = _changeset(packet, "proposer-b", 1)

    receipt = coordinator.commit_proposal(
        packet,
        author_id="proposer-a",
        namespace=NAMESPACE,
        expected_revisions={NAMESPACE: 1},
        approvals=(_approval(first),),
        parents={},
        now=NOW,
        canonicalize=_canonicalize,
        verify=_verify,
        max_approval_ttl_seconds=None,
    )
    assert receipt.revision == 2
    assert receipt.owner_id == "proposer-a"
    assert receipt.proposal_digest == first["proposal_digest"]
    assert receipt.approved_changes == tuple(first["changes"])
    assert coordinator.read_canonical(NAMESPACE) == (2, tuple(first["changes"]))
    assert len(coordinator._owners) == 1
    committed_owners = deepcopy(coordinator._owners)

    with pytest.raises(ValueError, match="^REBASE_REQUIRED$"):
        coordinator.commit_proposal(
            packet,
            author_id="proposer-b",
            namespace=NAMESPACE,
            expected_revisions={NAMESPACE: 1},
            approvals=(_approval(competing),),
            parents={},
            now=NOW,
            canonicalize=_canonicalize,
            verify=_verify,
            max_approval_ttl_seconds=None,
        )

    assert coordinator._revisions == {NAMESPACE: 2}
    assert coordinator._owners == committed_owners
    assert coordinator.read_canonical(NAMESPACE) == (2, tuple(first["changes"]))


def test_mfx27_patch_rejects_content_changed_after_approval() -> None:
    store = BitemporalStore()
    original = store.record_version(
        NAMESPACE,
        "escalation-rule",
        content="Escalate within two hours",
        valid_from="2026-01-01T00:00:00Z",
        known_from="2026-03-01T00:00:00Z",
        source_refs=("march-record",),
    )
    coordinator = ChangeCoordinator(corrections=store)
    correction_known_from = "2026-04-15T00:00:00Z"
    approved_content = "Escalate within one hour"
    approved_payload = {
        "namespace": NAMESPACE,
        "entry_id": "escalation-rule",
        "base_rev": 1,
        "content": approved_content,
        "valid_from": "2026-01-01T00:00:00Z",
        "valid_to": None,
        "known_from": correction_known_from,
        "source_refs": ("april-evidence",),
    }
    approval_digest = sha256(_canonicalize(approved_payload)).hexdigest()

    def apply_correction(content: str = approved_content):
        return coordinator.apply_correction(
            namespace=NAMESPACE,
            entry_id="escalation-rule",
            base_rev=1,
            content=content,
            valid_from="2026-01-01T00:00:00Z",
            known_from=correction_known_from,
            source_refs=("april-evidence",),
            approval_digest=approval_digest,
            expected_digest=approval_digest,
        )

    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        apply_correction("Escalate within three hours")

    assert store.history(NAMESPACE, "escalation-rule") == (original,)
    receipt = apply_correction()
    assert receipt.proposal_digest == approval_digest
    assert receipt.record.revision == 2
    assert receipt.record.supersedes_rev == 1
    history = (replace(original, known_to=correction_known_from), receipt.record)
    assert store.history(NAMESPACE, "escalation-rule") == history

    with pytest.raises(ValueError, match="^REBASE_REQUIRED$"):
        apply_correction()

    assert store.history(NAMESPACE, "escalation-rule") == history


def test_mfx11_resumes_pending_rebuild_without_replaying_completed_stages() -> None:
    coordinator = ChangeCoordinator(revisions={NAMESPACE: 1})
    packet = _packet()
    approved = _changeset(packet, "proposer-a", 1)
    source = _ref("source_version", "source-a")
    span = _ref("span", "span-a")
    index = _ref("index_unit", "index-a")
    edges: tuple[LineageEdge, ...] = (
        {"from_ref": index, "to_ref": span, "relation": "indexes"},
        {"from_ref": span, "to_ref": source, "relation": "parsed_from"},
    )
    completed: list[RefV1] = []

    def complete(ref: RefV1) -> StageOutput:
        completed.append(ref)
        return StageOutput(ref=ref, owner="proposer-a", edges=())

    def fail_on_span(ref: RefV1) -> StageOutput:
        if ref == span:
            raise RuntimeError("span failed")
        return complete(ref)

    run_stage = Mock(side_effect=fail_on_span)
    with pytest.raises(RuntimeError, match="^span failed$"):
        coordinator.commit_proposal(
            packet,
            author_id="proposer-a",
            namespace=NAMESPACE,
            expected_revisions={NAMESPACE: 1},
            approvals=(_approval(approved),),
            parents={},
            now=NOW,
            canonicalize=_canonicalize,
            verify=_verify,
            max_approval_ttl_seconds=None,
            lineage_edges=edges,
            changed_refs=(source,),
            dirty_budget=1,
            run_stage=run_stage,
        )

    assert coordinator._revisions == {NAMESPACE: 2}
    assert run_stage.call_args_list == [call(source), call(span)]
    digest = approved["proposal_digest"]
    assert coordinator.resume_rebuild(digest, run_stage=complete) == (span, index)
    assert coordinator.resume_rebuild(digest, run_stage=complete) == ()
    assert completed == [source, span, index]


def test_mfx11_commit_without_runner_keeps_dirty_stages_resumable() -> None:
    coordinator = ChangeCoordinator(revisions={NAMESPACE: 1})
    packet = _packet()
    approved = _changeset(packet, "proposer-a", 1)
    source = _ref("source_version", "source-a")
    span = _ref("span", "span-a")
    edges: tuple[LineageEdge, ...] = (
        {"from_ref": span, "to_ref": source, "relation": "parsed_from"},
    )

    receipt = coordinator.commit_proposal(
        packet,
        author_id="proposer-a",
        namespace=NAMESPACE,
        expected_revisions={NAMESPACE: 1},
        approvals=(_approval(approved),),
        parents={},
        now=NOW,
        canonicalize=_canonicalize,
        verify=_verify,
        max_approval_ttl_seconds=None,
        lineage_edges=edges,
        changed_refs=(source,),
    )

    assert coordinator.read_canonical(NAMESPACE) == (2, tuple(approved["changes"]))
    assert receipt.scheduled_refs == (source, span)

    run_stage = Mock(return_value=Mock(spec=StageOutput))
    digest = receipt.proposal_digest
    assert coordinator.resume_rebuild(digest, run_stage=run_stage) == (source, span)
    assert coordinator.resume_rebuild(digest, run_stage=run_stage) == ()
    assert run_stage.call_args_list == [call(source), call(span)]


def test_mfx40_rebase() -> None:
    page_id = "escalation"
    current_page = {"page_id": page_id, "revision": 2, "title": "Escalation", "text": "Current"}
    coordinator = ChangeCoordinator(pages={page_id: current_page.copy()})
    operations = ({"op": "set_text", "value": "Reviewed update"},)
    stale = build_wiki_patch(page_id, 1, operations)

    with pytest.raises(ValueError, match="^REBASE_REQUIRED$"):
        coordinator.apply_wiki_edit(page_id, stale, approved_digest=stale.digest)

    assert coordinator._pages == {page_id: current_page}
    rebased = build_wiki_patch(page_id, 2, operations)
    assert rebased.digest != stale.digest
    with pytest.raises(ValueError, match="^APPROVAL_MISMATCH$"):
        coordinator.apply_wiki_edit(page_id, rebased, approved_digest=stale.digest)

    assert coordinator._pages == {page_id: current_page}
    receipt = coordinator.apply_wiki_edit(page_id, rebased, approved_digest=rebased.digest)
    assert receipt.patch_digest == rebased.digest
    updated_page = {**current_page, "revision": 3, "text": "Reviewed update"}
    assert receipt.page == updated_page
    assert coordinator._pages == {page_id: updated_page}
