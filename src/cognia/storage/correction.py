"""In-memory bitemporal corrections with namespace-scoped revocation."""

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from threading import Lock


def _utc_time(value: str) -> datetime:
    if not isinstance(value, str) or "T" not in value or not value.endswith("Z"):
        raise ValueError("INVALID_TIME")
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("INVALID_TIME") from exc
    if timestamp.tzinfo is not UTC:
        raise ValueError("INVALID_TIME")
    return timestamp


def _contains(start: str, end: str | None, instant: datetime) -> bool:
    return _utc_time(start) <= instant and (end is None or instant < _utc_time(end))


@dataclass(frozen=True)
class CorrectionRecord:
    namespace: str
    entry_id: str
    revision: int
    content: str
    valid_from: str
    valid_to: str | None
    known_from: str
    known_to: str | None
    source_refs: tuple[str, ...]
    supersedes_rev: int | None

    def __post_init__(self) -> None:
        valid_start = _utc_time(self.valid_from)
        known_start = _utc_time(self.known_from)
        if self.valid_to is not None and _utc_time(self.valid_to) <= valid_start:
            raise ValueError("INVALID_TIME")
        if self.known_to is not None and _utc_time(self.known_to) <= known_start:
            raise ValueError("INVALID_TIME")
        object.__setattr__(self, "source_refs", tuple(self.source_refs))


class BitemporalStore:
    def __init__(self) -> None:
        self._versions: dict[tuple[str, str], tuple[CorrectionRecord, ...]] = {}
        self._revocations: dict[str, set[str]] = {}
        self._lock = Lock()

    def record_version(
        self,
        namespace: str,
        entry_id: str,
        *,
        content: str,
        valid_from: str,
        valid_to: str | None = None,
        known_from: str,
        source_refs: tuple[str, ...] = (),
    ) -> CorrectionRecord:
        key = (namespace, entry_id)
        with self._lock:
            if key in self._versions:
                raise ValueError("ALREADY_EXISTS")
            record = CorrectionRecord(
                namespace=namespace,
                entry_id=entry_id,
                revision=1,
                content=content,
                valid_from=valid_from,
                valid_to=valid_to,
                known_from=known_from,
                known_to=None,
                source_refs=source_refs,
                supersedes_rev=None,
            )
            self._versions[key] = (record,)
            return record

    def apply_correction(
        self,
        namespace: str,
        entry_id: str,
        *,
        base_rev: int,
        content: str,
        valid_from: str,
        valid_to: str | None = None,
        known_from: str,
        source_refs: tuple[str, ...] = (),
    ) -> CorrectionRecord:
        key = (namespace, entry_id)
        with self._lock:
            versions = self._versions[key]
            head = versions[-1]
            if base_rev != head.revision:
                raise ValueError("REBASE_REQUIRED")
            closed_head = replace(head, known_to=known_from)
            correction = replace(
                head,
                revision=head.revision + 1,
                content=content,
                valid_from=valid_from,
                valid_to=valid_to,
                known_from=known_from,
                source_refs=source_refs,
                supersedes_rev=head.revision,
            )
            self._versions[key] = (*versions[:-1], closed_head, correction)
            return correction

    def revoke(self, namespace: str, ref_id: str) -> None:
        with self._lock:
            self._revocations.setdefault(namespace, set()).add(ref_id)

    def query(
        self, namespace: str, *, valid_at: str, known_at: str
    ) -> tuple[CorrectionRecord, ...]:
        valid_time = _utc_time(valid_at)
        known_time = _utc_time(known_at)
        hits: list[CorrectionRecord] = []
        with self._lock:
            revoked = self._revocations.get(namespace, set())
            for (record_namespace, entry_id), versions in sorted(self._versions.items()):
                if record_namespace != namespace or entry_id in revoked:
                    continue
                if any(not revoked.isdisjoint(record.source_refs) for record in versions):
                    continue
                for record in versions:
                    if _contains(record.valid_from, record.valid_to, valid_time) and _contains(
                        record.known_from, record.known_to, known_time
                    ):
                        hits.append(record)
        return tuple(hits)

    def history(
        self, namespace: str, entry_id: str, *, include_revoked: bool = False
    ) -> tuple[CorrectionRecord, ...]:
        with self._lock:
            versions = self._versions.get((namespace, entry_id), ())
            if include_revoked:
                return versions
            revoked = self._revocations.get(namespace, set())
            if entry_id in revoked or any(
                not revoked.isdisjoint(record.source_refs) for record in versions
            ):
                return ()
            return versions
