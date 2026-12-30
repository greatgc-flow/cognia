"""Withhold whole entries until both audits clear the same candidate sequence."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType

from cognia.application.hermes_link_citations import AuditPlace, audit_citations
from cognia.application.hermes_link_decisions import DecisionResult
from cognia.application.hermes_link_export import Export, Item, render
from cognia.application.hermes_link_names import audit_names
from cognia.application.hermes_link_select import Selection


_FINDING_CODES = frozenset({
    "GRADE_MISSING", "GRADE_UNKNOWN", "GRADE_UNCONFIRMED", "GRADE_INELIGIBLE",
    "PART_COUNT", "PART_SET_MISMATCH", "PART_CHANGED", "PART_ENCODING", "PART_UNFINISHED",
    "HEADER_MISMATCH", "FENCE_OPEN", "FORBIDDEN_LINE", "ORIGINAL_UNKNOWN", "ORIGINAL_SAME",
    "ORIGINAL_METADATA_MISMATCH", "POLICY_WITHDRAWN", "POLICY_INELIGIBLE",
    "WITHHELD_NAME", "ORIGINAL_LITERAL", "LABEL_INVALID", "LABEL_COLLISION",
    "absent", "withheld", "not_allowed", "unresolved_locator", "range_reversed",
    "line_out_of_range", "trailing_text", "unmatched_name",
})


class AuditRefused(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class AuditedExport:
    items: tuple[Item, ...] = field(repr=False)
    export: Export = field(repr=False)
    rounds: int
    withheld_documents: int
    withheld_counts: Mapping[str, int]
    notes: Mapping[str, tuple[AuditPlace, ...]] = field(repr=False)


def _remove_rejected(items: tuple[Item, ...], rejected: set[str]) -> tuple[Item, ...]:
    return tuple(item for item in items if item.id not in rejected) if rejected else items


def audit_export(selection: Selection, decision: DecisionResult, *, rules_path: Path) -> AuditedExport:
    items = decision.items
    ids = tuple(item.id for item in items)
    decision.check_candidate_set(ids)
    owners = set(ids)
    if (len(owners) != len(ids) or tuple(item for item in selection.items if item.id in owners) != items
            or any(item.path != item.id or item.id not in selection.sources
                   or selection.sources[item.id].id != item.id for item in items)):
        raise AuditRefused("CANDIDATE_REFUSED")

    counts_by_id: dict[str, set[str]] = defaultdict(set)
    for refusal in (*selection.withheld, *decision.withheld):
        counts_by_id[refusal.id].add(refusal.code)
    withheld = set(counts_by_id) | decision.refused_ids | decision.withdrawn_ids
    if withheld & owners or any(item.id not in owners and item.id not in withheld for item in selection.items):
        raise AuditRefused("CANDIDATE_REFUSED")
    for owner in decision.withdrawn_ids:
        counts_by_id[owner].add("POLICY_WITHDRAWN")
    for owner in decision.refused_ids - counts_by_id.keys():
        counts_by_id[owner].add("POLICY_INELIGIBLE")

    for rounds in range(1, len(items) + 2):
        excluded = frozenset(withheld)
        named = audit_names(items, selection.sources, excluded)
        cited = audit_citations(replace(selection, items=items), withheld_ids=excluded, rules_path=rules_path)
        rejected = set()
        for findings in (named, cited.findings):
            for owner, places in findings.items():
                if not places:
                    continue
                if owner not in owners:
                    raise AuditRefused("OPEN_FINDING")
                rejected.add(owner)
                counts_by_id[owner].update(place.code for place in places)
        items = _remove_rejected(items, rejected)
        if not rejected:
            break
        owners.difference_update(rejected)
        withheld.update(rejected)
    else:
        raise AuditRefused("OPEN_FINDING")

    decision.check_candidate_set(tuple(item.id for item in items))
    count = len(withheld.intersection(selection.sources))
    result = render(selection.commit, items, withheld=(), withheld_documents=count, synthetic=selection.synthetic)
    totals: Counter[str] = Counter()
    for owner in withheld.intersection(selection.sources):
        totals.update({code if code in _FINDING_CODES else "AUDIT_FINDING" for code in counts_by_id[owner]})
    notes = {item.id: cited.notes[item.id] for item in items if item.id in cited.notes}
    return AuditedExport(items, result, rounds, count, MappingProxyType(dict(totals)), MappingProxyType(notes))
