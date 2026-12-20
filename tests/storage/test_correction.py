import pytest

from cognia.storage.correction import BitemporalStore, CorrectionRecord


NAMESPACE = "test-namespace"
ENTRY_ID = "approval-rule"
SOURCE_REF = "source-a"
JAN_START = "2026-01-01T00:00:00Z"
JAN_VALID_AT = "2026-01-15T00:00:00Z"
JAN_KNOWN_AT = "2026-01-20T00:00:00Z"
MAR_START = "2026-03-01T00:00:00Z"
MAR_SNAPSHOT = "2026-03-15T00:00:00Z"
APR_START = "2026-04-01T00:00:00Z"
APR_SNAPSHOT = "2026-04-15T00:00:00Z"
ORIGINAL_CONTENT = "Owner approval is required."
CORRECTED_CONTENT = "Owner approval and a ticket are required."


@pytest.fixture
def store() -> BitemporalStore:
    store = BitemporalStore()
    store.record_version(
        NAMESPACE,
        ENTRY_ID,
        content=ORIGINAL_CONTENT,
        valid_from=JAN_START,
        known_from=MAR_START,
        source_refs=(SOURCE_REF,),
    )
    return store


def _apply_april_correction(store: BitemporalStore) -> CorrectionRecord:
    return store.apply_correction(
        NAMESPACE,
        ENTRY_ID,
        base_rev=1,
        content=CORRECTED_CONTENT,
        valid_from=JAN_START,
        known_from=APR_START,
        source_refs=(SOURCE_REF,),
    )


def test_mfx27_valid(store: BitemporalStore) -> None:
    hits = store.query(NAMESPACE, valid_at=JAN_VALID_AT, known_at=MAR_SNAPSHOT)

    assert isinstance(hits, tuple)
    assert len(hits) == 1
    (record,) = hits
    assert (record.namespace, record.entry_id, record.revision) == (NAMESPACE, ENTRY_ID, 1)
    assert record.content == ORIGINAL_CONTENT


def test_mfx27_known(store: BitemporalStore) -> None:
    assert store.query(NAMESPACE, valid_at=JAN_VALID_AT, known_at=JAN_KNOWN_AT) == ()


def test_mfx27_april(store: BitemporalStore) -> None:
    (original,) = store.history(NAMESPACE, ENTRY_ID)
    correction = _apply_april_correction(store)

    history = store.history(NAMESPACE, ENTRY_ID)
    assert isinstance(history, tuple)
    assert len(history) == 2
    closed_original, new_head = history
    assert original.known_to is None
    assert closed_original.known_from == MAR_START
    assert closed_original.known_to == APR_START
    assert closed_original.revision == 1
    assert closed_original.content == ORIGINAL_CONTENT
    assert store.query(NAMESPACE, valid_at=JAN_VALID_AT, known_at=MAR_SNAPSHOT) == (
        closed_original,
    )

    assert new_head == correction
    assert new_head.revision == 2
    assert new_head.content == CORRECTED_CONTENT
    assert new_head.supersedes_rev == 1
    assert store.query(NAMESPACE, valid_at=JAN_VALID_AT, known_at=APR_START) == (new_head,)


def test_mfx24_history(store: BitemporalStore) -> None:
    _apply_april_correction(store)
    snapshots = (
        (JAN_VALID_AT, MAR_SNAPSHOT),
        (MAR_SNAPSHOT, MAR_SNAPSHOT),
        (APR_SNAPSHOT, APR_SNAPSHOT),
    )
    for valid_at, known_at in snapshots:
        assert len(store.query(NAMESPACE, valid_at=valid_at, known_at=known_at)) == 1

    store.revoke(NAMESPACE, SOURCE_REF)

    for valid_at, known_at in snapshots:
        assert store.query(NAMESPACE, valid_at=valid_at, known_at=known_at) == ()


def test_mfx24_history_suppresses_revoked_by_default(store: BitemporalStore) -> None:
    _apply_april_correction(store)
    store.revoke(NAMESPACE, SOURCE_REF)

    assert store.history(NAMESPACE, ENTRY_ID) == ()
    assert len(store.history(NAMESPACE, ENTRY_ID, include_revoked=True)) == 2


def test_mfx27_valid_before_start(store: BitemporalStore) -> None:
    assert store.query(
        NAMESPACE,
        valid_at="2025-12-15T00:00:00Z",
        known_at="2026-03-15T00:00:00Z",
    ) == ()


def test_mfx24_distinct_source_revocation() -> None:
    distinct_store = BitemporalStore()
    distinct_store.record_version(
        NAMESPACE,
        ENTRY_ID,
        content=ORIGINAL_CONTENT,
        valid_from=JAN_START,
        known_from=MAR_START,
        source_refs=("source-a",),
    )
    distinct_store.apply_correction(
        NAMESPACE,
        ENTRY_ID,
        base_rev=1,
        content=CORRECTED_CONTENT,
        valid_from=JAN_START,
        known_from=APR_START,
        source_refs=("source-b",),
    )
    distinct_store.revoke(NAMESPACE, "source-a")

    assert distinct_store.query(
        NAMESPACE, valid_at=JAN_VALID_AT, known_at=MAR_SNAPSHOT
    ) == ()
    assert distinct_store.query(
        NAMESPACE, valid_at=JAN_VALID_AT, known_at=APR_SNAPSHOT
    ) == ()
    assert distinct_store.history(NAMESPACE, ENTRY_ID) == ()
    assert len(distinct_store.history(NAMESPACE, ENTRY_ID, include_revoked=True)) == 2


def test_mfx12_correct(store: BitemporalStore) -> None:
    head = _apply_april_correction(store)
    history = store.history(NAMESPACE, ENTRY_ID)

    with pytest.raises(ValueError, match="^REBASE_REQUIRED$"):
        store.apply_correction(
            NAMESPACE,
            ENTRY_ID,
            base_rev=1,
            content="A ticket alone is sufficient.",
            valid_from=JAN_START,
            known_from=APR_SNAPSHOT,
            source_refs=(SOURCE_REF,),
        )

    assert len(history) == 2
    assert store.history(NAMESPACE, ENTRY_ID) == history
    assert store.query(NAMESPACE, valid_at=JAN_VALID_AT, known_at=APR_SNAPSHOT) == (head,)
