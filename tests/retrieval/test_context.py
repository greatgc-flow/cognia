"""F4 consumer oracles using F3 catalog pins and test-local adapters."""

from dataclasses import dataclass, field

import pytest

from cognia.retrieval import catalog, context


_PRIOR = "generation-1"
_CANDIDATE = "generation-2"
_OWNERS = (("P1", frozenset({"leaf-1"})), ("P2", frozenset({"leaf-2"})))
_REQUIRED = (("P1", "fts"), ("P2", "fts"))


@dataclass(frozen=True)
class _Policy:
    epoch: int
    allowed: frozenset[str]

    def allows(self, ref: str) -> bool:
        return ref in self.allowed


_LEAF_POLICY = _Policy(1, frozenset({"leaf-1", "leaf-2"}))


@dataclass
class _Shard:
    groups: dict = field(default_factory=dict)
    unavailable: frozenset[str] = frozenset()
    visits: list[tuple[str, str, str]] = field(default_factory=list)

    def fetch(self, generation: str, partition: str, leaf: str) -> tuple:
        self.visits.append((generation, partition, leaf))
        if partition in self.unavailable:
            raise TimeoutError(partition)
        return self.groups.get((generation, partition, leaf), ())


@dataclass
class _Lineage:
    edges: dict
    visits: list[str] = field(default_factory=list)

    def neighbors(self, ref: str, policy: context.Policy) -> tuple:
        self.visits.append(ref)
        return tuple(edge for edge in self.edges.get(ref, ()) if policy.allows(edge["ref"]))


def _reader(
    shard=None, *, generation=_PRIOR, owners=_OWNERS, required=_REQUIRED,
    received=None, lineage=None,
):
    if received is None:
        received = required
    pin = catalog.verify_generation(
        generation, owners, required,
        tuple((generation, partition, placement) for partition, placement in received),
    )
    if shard is None:
        shard = _Shard()
    if lineage is None:
        lineage = _Lineage({})
    return context.ContextReader(
        pin=pin,
        required=required,
        fetch=shard.fetch,
        neighbors=lineage.neighbors,
    )


def _build(reader, *, strict=False, max_tokens=100):
    return reader.build(
        seed_leaves=("leaf-1",), policy=_LEAF_POLICY, strict=strict,
        max_leaves=2, max_tokens=max_tokens,
    )


def test_mfx18_group():
    group = {
        "id": "deployment",
        "members": (("rule", 40), ("exception", 30)),
    }
    shard = _Shard(groups={(_PRIOR, "P1", "leaf-1"): (group,)})

    result = _build(_reader(shard), strict=True, max_tokens=50)

    assert (result.groups, result.used_tokens, result.omitted_group_ids) == (
        (), 0, ("deployment",),
    )


def test_mfx20_partial():
    shard = _Shard(unavailable=frozenset({"P2"}))
    reader = _reader(shard)

    result = reader.build(
        seed_leaves=("leaf-1", "leaf-2"), policy=_LEAF_POLICY, strict=False,
        max_leaves=2, max_tokens=100,
    )

    assert (result.status, result.gaps) == ("PARTIAL", (("P2", None),))


def test_mfx20_strict():
    shard = _Shard(unavailable=frozenset({"P2"}))

    result = _build(_reader(shard), strict=True)

    assert (result.status, result.error_code) == ("FAILED", "INCOMPLETE_COVERAGE")


def test_x22_route():
    owners = (*_OWNERS, ("P3", frozenset({"restricted-leaf"})))
    required = (*_REQUIRED, ("P3", "fts"))
    shard = _Shard()
    reader = _reader(shard, owners=owners, required=required)

    _build(reader, strict=True)

    assert sorted(shard.visits) == [(_PRIOR, "P1", "leaf-1"), (_PRIOR, "P2", "leaf-2")]


def test_x23_cycle():
    refs = tuple(f"node-{index:03}" for index in range(201))
    edges = tuple({"ref": ref} for ref in refs)
    lineage = _Lineage({"root": edges, refs[0]: (edges[0], edges[1])})
    reader = _reader(lineage=lineage)
    policy = _Policy(1, frozenset(("root", *refs)))

    page = reader.trace("root", policy=policy, max_nodes=200)
    first_page_visits = tuple(ref for ref in lineage.visits if ref != "root")
    cursor = page["next_cursor"]
    resumed = reader.trace("root", policy=policy, max_nodes=200, cursor=cursor)

    assert (
        len(first_page_visits) <= 200, 0 < len(page["refs"]) <= 200, bool(cursor),
        sorted(page["refs"] + resumed["refs"]), resumed["next_cursor"],
    ) == (True, True, True, sorted(refs), None)


def test_mfx16_trace():
    public = {"ref": "public-source", "text": "visible", "score": 1, "anchor": "public-anchor"}
    restricted = {
        "ref": "restricted-source", "text": "restricted-text",
        "score": 73, "anchor": "restricted-anchor",
    }
    reader = _reader(lineage=_Lineage({"root": (public, restricted)}))
    allowed = _Policy(3, frozenset({"root", "public-source", "restricted-source"}))
    denied = _Policy(4, frozenset({"root", "public-source"}))

    visible = reader.trace("root", policy=allowed, max_nodes=10)
    filtered = reader.trace("root", policy=denied, max_nodes=10)
    control = _reader(lineage=_Lineage({"root": (public,)})).trace(
        "root", policy=denied, max_nodes=10,
    )

    assert (set(visible["refs"]), filtered, filtered["refs"]) == (
        {"public-source", "restricted-source"}, control, ("public-source",),
    )


def test_mfx16_denied_edges_at_limit_match_empty_page():
    policy = _Policy(1, frozenset({"root"}))
    hidden = _Lineage({"root": ({"ref": "private-1"}, {"ref": "private-2"})})
    control = _reader().trace("root", policy=policy, max_nodes=2, max_edges=1)

    page = _reader(lineage=hidden).trace("root", policy=policy, max_nodes=2, max_edges=1)

    assert page == control == {"refs": (), "next_cursor": None, "depth_limited": False}


def test_mfx16_epoch_change_during_final_filter_discards_entire_page():
    class ChangingPolicy:
        epoch = 1
        saw_first = False
        final_filter = False

        def allows(self, ref: str) -> bool:
            if ref == "root" and self.saw_first:
                self.final_filter = True
            elif ref == "first":
                self.saw_first = True
                if self.final_filter:
                    self.epoch += 1
            return True

    policy = ChangingPolicy()
    lineage = _Lineage({"root": ({"ref": "first"}, {"ref": "second"})})
    page = _reader(lineage=lineage).trace("root", policy=policy, max_nodes=1, max_depth=1)

    assert policy.epoch == 2
    assert page == {"refs": (), "next_cursor": None, "depth_limited": False}


def test_x23_shorter_path_reaches_y_across_pages():
    lineage = _Lineage({
        "root": ({"ref": "A"}, {"ref": "X"}),
        "A": ({"ref": "X"},),
        "X": ({"ref": "Y"},),
    })
    reader = _reader(lineage=lineage)
    policy = _Policy(1, frozenset({"root", "A", "X", "Y"}))
    cursor = None
    refs = []
    for _ in range(6):
        page = reader.trace("root", policy=policy, max_nodes=1, max_depth=2, cursor=cursor)
        refs.extend(page["refs"])
        cursor = page["next_cursor"]
        if cursor is None:
            break

    assert (sorted(refs), cursor) == (["A", "X", "Y"], None)


def test_context_catalog_lookup():
    shard = _Shard()
    reader = _reader(shard)

    owner = reader.lookup("leaf-2")

    assert (owner, shard.visits) == ("P2", [])


def test_context_catalog_pin():
    prior_group = {"id": "prior-rule", "members": (("prior-rule", 15),)}
    candidate_group = {"id": "candidate-rule", "members": (("candidate-rule", 15),)}
    shard = _Shard(groups={
        (_PRIOR, "P1", "leaf-1"): (prior_group,),
        (_CANDIDATE, "P2", "leaf-1"): (candidate_group,),
    })
    prior = _reader(shard)
    before = _build(prior, strict=True)
    candidate = _reader(shard, generation=_CANDIDATE, owners=(
        ("P1", frozenset({"leaf-2"})), ("P2", frozenset({"leaf-1"})),
    ))
    changed = _build(candidate, strict=True)
    after = _build(prior, strict=True)

    assert (
        (before.generation, before.groups),
        (prior.lookup("leaf-1"), after.generation, after.groups),
        (candidate.lookup("leaf-1"), changed.generation, changed.groups),
    ) == (
        (_PRIOR, (prior_group,)),
        ("P1", _PRIOR, (prior_group,)),
        ("P2", _CANDIDATE, (candidate_group,)),
    )


def test_context_gap_shape():
    reader = _reader(received=(("P1", "fts"),))

    result = _build(reader, strict=True)

    # F3 uses None for a whole-partition gap when no receipt exists.
    assert result.gaps == (("P2", None),)


def test_context_empty_requirements():
    owners = (*_OWNERS, ("P-empty", frozenset({"empty-leaf"})))
    reader = _reader(owners=owners)
    policy = _Policy(1, _LEAF_POLICY.allowed | {"empty-leaf"})

    result = reader.build(
        seed_leaves=("leaf-1",), policy=policy, strict=True, max_leaves=3, max_tokens=100,
    )

    assert result.gaps == ()


@dataclass
class _RevocablePolicy:
    epoch: int = 1

    def allows(self, ref: str) -> bool:
        return self.epoch == 1


@pytest.mark.parametrize("strict", [False, True])
def test_mfx16_revocation_during_fetch_discards_entire_context(strict):
    policy = _RevocablePolicy()

    class RevokingShard(_Shard):
        def fetch(self, generation, partition, leaf):
            policy.epoch += 1
            return (
                {"id": "packed", "members": (("rule", 1),)},
                {"id": "omitted", "members": (("rule", 101),)},
            )

    reader = _reader(RevokingShard(), received=(("P1", "fts"),))
    result = reader.build(
        seed_leaves=("leaf-1",), policy=policy, strict=strict, max_leaves=2, max_tokens=100,
    )

    assert policy.epoch == 2
    assert result == context.ContextResult(_PRIOR, "OK", ())


def test_mfx18_packed_groups_isolate_adapter_and_prior_reads():
    group = {"id": "original", "members": (("rule", 3),)}
    reader = _reader(_Shard(groups={(_PRIOR, "P1", "leaf-1"): (group,)}))
    first = _build(reader)
    first.groups[0]["id"] = "edited"
    second = _build(reader)
    assert second.groups[0]["id"] == group["id"] == "original"
    group["members"] = ()
    assert second.groups[0]["members"] == (("rule", 3),)


def test_x22_strict_expansion_is_equivalent_across_owner_permutations():
    shard = _Shard(groups={
        (_PRIOR, partition, leaf): ({"id": leaf, "members": ((leaf, 1),)},)
        for partition, leaves in _OWNERS for leaf in leaves
    })

    def build(owners):
        return _reader(shard, owners=owners).build(
            seed_leaves=(), policy=_LEAF_POLICY, strict=True, max_leaves=2, max_tokens=1,
        )

    result = build(_OWNERS)
    assert result == build(_OWNERS[::-1])
    assert result.groups[0]["id"] == "leaf-1"
    assert result.omitted_group_ids == ("leaf-2",)


@pytest.mark.parametrize("change", ["root", "policy", "epoch", "depth", "reader", "unknown", "invalid"])
def test_x23_invalid_cursor_rejected_before_lineage_access(change):
    lineage = _Lineage({"root": ({"ref": "a"}, {"ref": "b"})})
    reader = _reader(lineage=lineage)
    policy = _RevocablePolicy()
    cursor = reader.trace("root", policy=policy, max_nodes=1)["next_cursor"]
    assert cursor
    lineage.visits.clear()
    if change == "reader":
        reader = _reader(lineage=lineage)
    elif change == "policy":
        policy = _RevocablePolicy()
    elif change == "epoch":
        policy.epoch += 1
    elif change == "unknown":
        cursor = ("a" if cursor[0] != "a" else "b") + cursor[1:]
    elif change == "invalid":
        cursor = ""

    with pytest.raises(ValueError, match="Invalid trace cursor"):
        reader.trace(
            "other" if change == "root" else "root", policy=policy, max_nodes=1,
            cursor=cursor, max_depth=2 if change == "depth" else 8,
        )
    assert lineage.visits == []


def test_mfx16_unfiltered_adapter_cannot_expose_or_expand_denied_refs():
    class UnfilteredLineage(_Lineage):
        def neighbors(self, ref, policy):
            self.visits.append(ref)
            return self.edges.get(ref, ())

    lineage = UnfilteredLineage({
        "root": ({"ref": "private"}, {"ref": "public"}),
        "private": ({"ref": "indirect"},),
    })
    policy = _Policy(1, frozenset({"root", "public", "indirect"}))
    page = _reader(lineage=lineage).trace("root", policy=policy, max_nodes=10)
    assert page == {"refs": ("public",), "next_cursor": None, "depth_limited": False}
    assert lineage.visits == ["root", "public"]


def test_x23_candidate_lineage_changes_leave_prior_reads_and_cursor_pinned():
    by_generation = {
        _PRIOR: _Lineage({"root": ({"ref": "a"}, {"ref": "prior"})}),
        _CANDIDATE: _Lineage({"root": ({"ref": "a"}, {"ref": "prior"})}),
    }
    prior = _reader(generation=_PRIOR, lineage=by_generation[_PRIOR])
    candidate = _reader(generation=_CANDIDATE, lineage=by_generation[_CANDIDATE])
    policy = _Policy(1, frozenset({"root", "a", "prior", "candidate"}))
    before = prior.trace("root", policy=policy, max_nodes=10)
    first = prior.trace("root", policy=policy, max_nodes=1)
    assert first["refs"] == ("a",) and first["next_cursor"]

    by_generation[_CANDIDATE].edges["root"] = ({"ref": "a"}, {"ref": "candidate"})
    assert candidate.trace("root", policy=policy, max_nodes=10)["refs"] == ("a", "candidate")
    resumed = prior.trace("root", policy=policy, max_nodes=10, cursor=first["next_cursor"])
    assert resumed["refs"] == ("prior",)
    assert resumed["next_cursor"] is None
    assert prior.trace("root", policy=policy, max_nodes=10) == before
    assert before["refs"] == ("a", "prior")
