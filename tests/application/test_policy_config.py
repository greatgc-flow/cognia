"""NC1 offline oracles for the five consumed operator settings."""

from contextlib import ExitStack, nullcontext
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from struct import pack
import tomllib
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest

from cognia.application.policy_config import (
    load_policy_slo_config,
    PolicyConfig,
    PolicyConfigError,
    RuntimePolicySloConfig,
    SloConfig,
)
from cognia.application import evidence, evidence_config, guard, wiring
from cognia.application.facade import Facade
from cognia.compiler.wiki import plan_wiki_maintenance
from cognia.contracts.lab import HostCapabilities, JobKind, JobState, LabError, ResourceRequest
from cognia.contracts.ports import AuthorityContext
from cognia.domain.review import validate_review
from cognia.runtime.admission import ResourceAdmission, Verdict


NOW = datetime(2026, 12, 21, tzinfo=UTC)
GIB = 1024**3
DEFAULTS = RuntimePolicySloConfig(
    policy=PolicyConfig(approval_ttl_max_seconds=None, wiki_cooldown_seconds=604_800),
    slo=SloConfig(query_fanout_cap=None, query_hard_deadline_ms=None, disk_free_floor_bytes=0),
)


def _evidence_toml(data_root, import_root):
    return f"""\
[[evidence]]
service_root = {json.dumps(data_root.as_posix())}
namespace = "notes"
actor = "service-user"
scopes = ["local"]
role = "owner"
policy_epoch = 7
policy = "local-evidence"
root_id = "documents"
profile = "builtin-local"
import_roots = {{ documents = {json.dumps(import_root.as_posix())} }}
"""


def test_evidence_config_requires_explicit_ttl():
    identity = AuthorityContext("owner", "notes", ("local",), None, "owner", 7)
    policy = evidence_config._LocalEvidencePolicy(identity, DEFAULTS.slo)
    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        evidence_config._LocalEvidenceConfig(Path("service"), identity, policy, "documents", {})


def test_evidence_provision_requires_explicit_ttl():
    location = Path("service.toml")
    with pytest.raises(TypeError, match="max_approval_ttl_seconds"):
        evidence_config.provision(Path("service"), (location, location), [], DEFAULTS.slo)


def test_nc1_defaults_on_missing_file_and_missing_tables(tmp_path, monkeypatch):
    service = tmp_path / "service.toml"
    data_root = tmp_path / "data"
    import_root = tmp_path / "documents"
    data_root.mkdir()
    import_root.mkdir()
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(service))
    provisioning = _evidence_toml(data_root, import_root)
    assert load_policy_slo_config() == DEFAULTS
    for content in ("", provisioning):
        service.write_text(content, encoding="utf-8")
        assert load_policy_slo_config() == DEFAULTS

    service.write_text(provisioning + "\n[policy]\n[slo]\n", encoding="utf-8")
    assert load_policy_slo_config() == DEFAULTS
    config = evidence_config.load(data_root)
    assert config is not None
    assert config.service_root == data_root.resolve()
    assert config.registered_roots == {("notes", "documents"): import_root.resolve()}


def test_nc1_overrides_from_single_toml(tmp_path, monkeypatch):
    monkeypatch.delenv("COGNIA_SERVICE_CONFIG", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    service = tmp_path / "cognia" / "service.toml"
    service.parent.mkdir()
    service.write_text(
        "[policy]\napproval_ttl_max_seconds = 3600\n"
        "[slo]\nquery_fanout_cap = 128\ndisk_free_floor_bytes = 1073741824\n",
        encoding="utf-8",
    )
    assert load_policy_slo_config() == RuntimePolicySloConfig(
        policy=PolicyConfig(approval_ttl_max_seconds=3600, wiki_cooldown_seconds=604_800),
        slo=SloConfig(query_fanout_cap=128, query_hard_deadline_ms=None, disk_free_floor_bytes=GIB),
    )


@pytest.mark.parametrize(("content", "code"), [
    ("[policy", "INVALID_CONFIG_SYNTAX"),
    ("policy = []", "INVALID_CONFIG_TYPE"),
    ("[slo]\nquery_fanout_cap = true", "INVALID_CONFIG_TYPE"),
    ("[policy]\nwiki_cooldown_seconds = 1.0", "INVALID_CONFIG_TYPE"),
    ("[other]", "UNKNOWN_CONFIG_KEY"),
    ("[policy]\ncursor_ttl_seconds = 300", "UNKNOWN_CONFIG_KEY"),
    ("[policy]\nprotected_data_admission = 'denied'", "UNKNOWN_CONFIG_KEY"),
    ("[slo]\nrpo_crash_restart_seconds = 0", "UNKNOWN_CONFIG_KEY"),
    ("[slo]\nquery_fanout_cap = 129", "OUT_OF_RANGE"),
    ("[slo]\nquery_fanout_cap = 0", "OUT_OF_RANGE"),
    ("[slo]\nquery_hard_deadline_ms = 0", "OUT_OF_RANGE"),
    ("[slo]\ndisk_free_floor_bytes = -1", "OUT_OF_RANGE"),
    ("[policy]\napproval_ttl_max_seconds = 0", "OUT_OF_RANGE"),
    ("[policy]\nwiki_cooldown_seconds = -1", "OUT_OF_RANGE"),
])
def test_nc1_strict_validation_rejects_unknown_immutable_and_out_of_range(tmp_path, content, code):
    service = tmp_path / "service.toml"
    service.write_text(content, encoding="utf-8")
    with pytest.raises(PolicyConfigError) as error:
        load_policy_slo_config(service)
    assert error.value.code == code


@pytest.mark.parametrize("limit", [None, 3600])
def test_nc1_review_enforces_only_configured_approval_ttl_max(limit):
    change = {"author_id": "author", "namespace": "notes", "changes": [], "expected_revisions": {}}

    def canonicalize(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")

    digest = sha256(b"cognia.review.v1\n" + canonicalize(change)).hexdigest()
    approval = {
        "proposal_digest": digest, "reviewer_id": "reviewer", "decision": "APPROVE",
        "policy_epoch": 7, "signature": b"fixture-signature",
    }
    options = {} if limit is None else {"max_approval_ttl_seconds": limit}

    def review(ttl):
        expires_at = (NOW + timedelta(seconds=ttl)).isoformat().replace("+00:00", "Z")
        timestamps = {"expires_at": expires_at}
        if limit is not None:
            timestamps["issued_at"] = NOW.isoformat().replace("+00:00", "Z")
        return validate_review(
            change, approval | timestamps, {}, now=NOW,
            canonicalize=canonicalize, verify=Mock(return_value=True), **options,
        )

    if limit is None:
        assert review(604_801) == digest
    else:
        assert review(limit) == digest
        with pytest.raises(ValueError, match="^APPROVAL_TTL_EXCEEDED$"):
            review(limit + 1)


@pytest.mark.parametrize("limit", [-1, 0, True])
def test_nc1_review_rejects_invalid_direct_ttl_limit(limit):
    with pytest.raises(ValueError, match="^NONCANONICAL$"):
        validate_review(
            {}, {}, {}, now=NOW, canonicalize=Mock(), verify=Mock(),
            max_approval_ttl_seconds=limit,
        )


@pytest.mark.parametrize(("now", "moved_at", "seconds"), [
    (None, NOW, 60),
    (NOW.replace(tzinfo=None), NOW, 60),
    (NOW, NOW.replace(tzinfo=None), 60),
    (NOW, NOW, -1),
])
def test_nc1_wiki_rejects_invalid_direct_cooldown(now, moved_at, seconds):
    with pytest.raises(ValueError, match="^INVALID_COOLDOWN$"):
        plan_wiki_maintenance(
            {"exceptions": None}, {"exceptions": 3010}, cooldown_active=set(),
            now=now, last_moved_at={"exceptions": moved_at}, cooldown_seconds=seconds,
        )


@pytest.mark.parametrize(("seconds", "boundary"), [(None, 604_800), (60, 60)])
def test_nc1_wiki_enforces_cooldown_duration(seconds, boundary):
    options = {} if seconds is None else {"cooldown_seconds": seconds}

    def plan(age):
        return plan_wiki_maintenance(
            {"policy": None, "exceptions": "policy"}, {"exceptions": 3010},
            cooldown_active=set(), now=NOW,
            last_moved_at={"exceptions": NOW - timedelta(seconds=age)}, **options,
        )

    blocked = plan(boundary - 1)
    assert blocked.blocked_cooldown_nodes == ("exceptions",)
    assert blocked.proposals == ()
    eligible = plan(boundary)
    assert eligible.blocked_cooldown_nodes == ()
    assert len(eligible.proposals) == 1
    assert eligible.proposals[0].node_id == "exceptions"


@pytest.mark.parametrize("age", [59, 60])
def test_nc1_wiki_uses_elapsed_cooldown_across_dst(age):
    transition = datetime(2026, 3, 8, 7, tzinfo=UTC)
    # TZif fixture with one spring-forward transition, independent of system tzdata.
    tzif = (
        pack(">4sc15x6i", b"TZif", b"\0", 0, 0, 0, 1, 2, 8)
        + pack(">iBibBibB", int(transition.timestamp()), 1, -18000, 0, 0, -14400, 1, 4)
        + b"EST\0EDT\0"
    )
    zone = ZoneInfo.from_file(BytesIO(tzif), key="Test/SpringForward")
    now = transition + timedelta(seconds=30)
    plan = plan_wiki_maintenance(
        {"policy": None, "exceptions": "policy"}, {"exceptions": 3010},
        cooldown_active=set(), now=now.astimezone(zone),
        last_moved_at={"exceptions": (now - timedelta(seconds=age)).astimezone(zone)},
        cooldown_seconds=60,
    )
    assert plan.blocked_cooldown_nodes == (("exceptions",) if age < 60 else ())
    assert tuple(proposal.node_id for proposal in plan.proposals) == (
        () if age < 60 else ("exceptions",)
    )


@pytest.fixture
def guarded_read():
    identity = AuthorityContext("service-reader", "notes", ("local",), "pin1", "reader", 7)
    policy = Mock()
    policy.authorize.return_value = True
    send = Mock(return_value="forwarded")
    payload = {"ref": {"namespace": "notes", "kind": "span", "id": "doc:1", "revision": 1}}

    def forward(fanout, deadline_ms, *, max_fanout=8, max_query_deadline_ms=5000):
        deadline = NOW + timedelta(milliseconds=deadline_ms)
        request = {
            "version": "1.0", "request_id": "req1", "trace_id": "trace1",
            "namespace": "notes", "scope_ids": ["local"], "snapshot": "pin1",
            "deadline_at": deadline.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "budget": {"max_bytes": 1024, "max_items": 10, "max_tokens": 100, "max_fanout": fanout},
            "payload": payload,
        }
        return guard.forward(
            "read", request, identity=identity, policy=policy, now=NOW, send=send,
            max_fanout=max_fanout, max_query_deadline_ms=max_query_deadline_ms,
        )

    return forward, send, payload


def test_nc1_guard_enforces_fanout_and_query_deadline(guarded_read):
    forward, send, payload = guarded_read
    assert forward(8, 5000) == "forwarded"
    with pytest.raises(ValueError, match="^BUDGET_EXHAUSTED$"):
        forward(9, 5000)
    with pytest.raises(ValueError, match="^BUDGET_EXHAUSTED$"):
        forward(8, 5001)
    send.assert_called_once_with("read", payload, "pin1")


def test_nc1_guard_allows_capture_over_query_fanout_cap():
    identity = AuthorityContext("service-owner", "notes", ("local",), "pin1", "owner", 7)
    payload = {"root_id": "documents", "relative_path": "note.txt"}
    request = {
        "version": "1.0", "request_id": "req1", "trace_id": "trace1",
        "namespace": "notes", "scope_ids": ["local"], "snapshot": "pin1",
        "deadline_at": "2026-12-21T00:00:02Z", "idempotency_key": "capture1",
        "budget": {"max_bytes": 1024, "max_items": 10, "max_tokens": 100, "max_fanout": 2},
        "payload": payload,
    }
    policy = Mock()
    policy.authorize.return_value = True
    send = Mock(return_value="forwarded")
    assert guard.forward(
        "capture", request, identity=identity, policy=policy, now=NOW, send=send,
        max_fanout=1, max_query_deadline_ms=1000,
    ) == "forwarded"
    send.assert_called_once_with("capture", payload, "pin1")


@pytest.mark.parametrize(("option", "key", "value", "code"), [
    ("max_fanout", "query_fanout_cap", True, "INVALID_CONFIG_TYPE"),
    ("max_fanout", "query_fanout_cap", 0, "OUT_OF_RANGE"),
    ("max_fanout", "query_fanout_cap", 129, "OUT_OF_RANGE"),
    ("max_query_deadline_ms", "query_hard_deadline_ms", 5000.0, "INVALID_CONFIG_TYPE"),
    ("max_query_deadline_ms", "query_hard_deadline_ms", 0, "OUT_OF_RANGE"),
])
def test_nc1_guard_rejects_invalid_slo_limits(guarded_read, option, key, value, code):
    forward, send, _ = guarded_read
    with pytest.raises(PolicyConfigError, match=rf"^{code}: slo\.{key}$"):
        forward(1, 1, **{option: value})
    send.assert_not_called()


def test_nc1_public_service_path_honors_override_and_local_fallback(monkeypatch):
    from cognia.application.policy_config import service_config_path

    monkeypatch.setenv("LOCALAPPDATA", "local-app-data")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", "custom.toml")
    assert service_config_path() == Path("custom.toml")
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", "")
    assert service_config_path() is None
    monkeypatch.delenv("COGNIA_SERVICE_CONFIG")
    assert service_config_path() == Path("local-app-data") / "cognia" / "service.toml"


def test_nc1_admission_enforces_disk_free_floor():
    caps = HostCapabilities(
        os="windows", python="3.12", cpu_logical=8, ram_total_bytes=32 * GIB,
        ram_free_bytes=24 * GIB, disk_free_bytes=25 * GIB, gpus=(),
    )
    admission = ResourceAdmission(caps, disk_free_floor_bytes=20 * GIB)
    five_gib = ResourceRequest(ram_bytes=0, vram_bytes=0, disk_bytes=5 * GIB, gpu_exclusive=False)
    six_gib = ResourceRequest(ram_bytes=0, vram_bytes=0, disk_bytes=6 * GIB, gpu_exclusive=False)

    assert admission.admit("fits", five_gib).verdict is Verdict.ADMIT
    rejected = admission.admit("too-large", six_gib)
    assert rejected.verdict is Verdict.REJECT
    assert rejected.error is not None and rejected.error.code == "INSUFFICIENT_DISK"
    queued = admission.admit("contended", five_gib)
    assert queued.verdict is Verdict.QUEUE
    assert queued.error is not None and queued.error.code == "INSUFFICIENT_DISK"
    admission.release("fits")
    assert admission.admit("contended", five_gib).verdict is Verdict.ADMIT


@pytest.mark.parametrize("floor", [-1, True])
def test_nc1_admission_rejects_invalid_direct_disk_free_floor(floor):
    caps = HostCapabilities(
        os="windows", python="3.12", cpu_logical=8, ram_total_bytes=32 * GIB,
        ram_free_bytes=24 * GIB, disk_free_bytes=25 * GIB, gpus=(),
    )
    with pytest.raises(ValueError, match="^INVALID_DISK_FLOOR$"):
        ResourceAdmission(caps, disk_free_floor_bytes=floor)


def test_nc1_example_toml_parses_to_compatibility_defaults():
    example = Path(__file__).resolve().parents[2] / "src/cognia/application/service.example.toml"
    assert example.is_file()
    assert load_policy_slo_config(example) == RuntimePolicySloConfig() == DEFAULTS


@pytest.fixture
def service_file(tmp_path, monkeypatch):
    service = tmp_path / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(service))
    return service


@pytest.mark.parametrize(("setting", "limit"), [
    ("query_fanout_cap", 1),
    ("query_hard_deadline_ms", 1000),
])
def test_nc1_evidence_start_enforces_query_slo_with_one_toml_read(
    service_file, monkeypatch, setting, limit,
):
    data_root = service_file.parent / "data"
    import_root = service_file.parent / "documents"
    import_root.mkdir()
    service_file.write_text(
        f"[slo]\n{setting} = {limit}\n" + _evidence_toml(data_root, import_root),
        encoding="utf-8",
    )
    loader = Mock(wraps=tomllib.load)
    monkeypatch.setattr(tomllib, "load", loader)
    monkeypatch.setattr(evidence, "_now", lambda: NOW)
    service = evidence.open_evidence(data_root)
    assert service is not None
    loader.assert_called_once()
    request = {
        "version": "1.0", "request_id": "req1", "trace_id": "trace1",
        "namespace": "notes", "scope_ids": ["local"], "snapshot": "latest",
        "deadline_at": "2026-12-21T00:00:02Z",
        "budget": {"max_bytes": 1024, "max_items": 10, "max_tokens": 100, "max_fanout": 2},
        "payload": {"ref": {"namespace": "notes", "kind": "span", "id": "doc:1", "revision": 1}},
    }
    for _ in range(2):
        result = service.dispatch("read", request)
        assert result["error"]["code"] == "BUDGET_EXHAUSTED"
    loader.assert_called_once()


def _facade(dispatcher, *, slo=None):
    policy = Mock()
    policy.authorize.return_value = True
    return Facade(
        dispatcher, policy=policy, current_epoch=lambda _: 7,
        resolve_pin=lambda _, pin: pin, clock=lambda: NOW, slo=slo,
    )


@pytest.mark.parametrize(("setting", "limit"), [
    ("query_fanout_cap", 1),
    ("query_hard_deadline_ms", 1000),
])
def test_nc1_facade_rejects_query_over_configured_slo(service_file, setting, limit):
    dispatcher = Mock()
    dispatcher.dispatch.side_effect = ValueError("NOT_FOUND")
    identity = AuthorityContext("service-reader", "notes", ("local",), "pin1", "reader", 7)
    request = {
        "version": "1.0", "request_id": "req1", "trace_id": "trace1",
        "namespace": "notes", "scope_ids": ["local"], "snapshot": "pin1",
        "deadline_at": "2026-12-21T00:00:06Z",
        "budget": {"max_bytes": 1024, "max_items": 10, "max_tokens": 100, "max_fanout": 9},
        "payload": {"ref": {"namespace": "notes", "kind": "span", "id": "doc:1", "revision": 1}},
    }
    _, baseline = _facade(dispatcher).execute("read", request, identity=identity, client="test")
    assert baseline["error"]["code"] == "NOT_FOUND"
    dispatcher.dispatch.reset_mock()

    service_file.write_text(f"[slo]\n{setting} = {limit}\n", encoding="utf-8")
    configured_facade = _facade(dispatcher, slo=load_policy_slo_config().slo)
    _, configured = configured_facade.execute("read", request, identity=identity, client="test")
    assert configured["error"]["code"] == "BUDGET_EXHAUSTED"
    dispatcher.dispatch.assert_not_called()


@pytest.fixture
def lab_startup(monkeypatch):
    caps = HostCapabilities(
        os="linux", python="3.12", cpu_logical=8, ram_total_bytes=32 * GIB,
        ram_free_bytes=24 * GIB, disk_free_bytes=25 * GIB, gpus=(),
    )
    monkeypatch.setattr(wiring, "SystemHostProbe", Mock(return_value=Mock(probe=Mock(return_value=caps))))
    monkeypatch.setattr(wiring, "prepare_data_root", lambda root: root)
    monkeypatch.setattr(wiring, "open_namespace", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(wiring, "BlobStore", lambda root: Mock(root=root))
    monkeypatch.setattr(wiring, "SQLiteArtifactRegistry", Mock())
    monkeypatch.setattr(wiring, "read_bundles", Mock(return_value={
        "cpu": Mock(release=Mock(variant="cpu"), installed=Mock(return_value=None)),
    }))
    for adapter in ("LlamaCppEngine", "TransformersEngine", "HfHubCatalog", "HttpsFetcher"):
        monkeypatch.setattr(wiring, adapter, Mock())


def test_nc1_build_service_rejects_job_below_configured_disk_floor(service_file, lab_startup):
    resources = ResourceRequest(ram_bytes=0, vram_bytes=0, disk_bytes=6 * GIB, gpu_exclusive=False)

    baseline_root = service_file.parent / "baseline"
    baseline_root.mkdir()
    baseline = wiring.build_service(baseline_root)
    try:
        job = baseline.store.submit(JobKind.GENERATE, "baseline", {}, resources)
        assert baseline.store.claim(job.job_id).state == JobState.RUNNING
    finally:
        baseline.store.close()

    service_file.write_text(f"[slo]\ndisk_free_floor_bytes = {24 * GIB}\n", encoding="utf-8")
    configured_root = service_file.parent / "configured"
    configured_root.mkdir()
    configured = wiring.build_service(configured_root)
    try:
        job = configured.store.submit(JobKind.GENERATE, "configured", {}, resources)
        with pytest.raises(LabError) as error:
            configured.store.claim(job.job_id)
        assert error.value.info.code == "INSUFFICIENT_DISK"
    finally:
        configured.store.close()


def test_nc1_owned_builder_accepts_legacy_arguments(tmp_path, lab_startup):
    service = wiring._build_owned_service(wiring.BlobStore(tmp_path), False, None)
    service.store.close()


def test_nc1_build_service_uses_legacy_builder_call_without_disk_floor(service_file, lab_startup, monkeypatch):
    build = wiring._build_owned_service

    def legacy_builder(blobs, install_llama, runtime_archives):
        return build(blobs, install_llama, runtime_archives)

    monkeypatch.setattr(wiring, "_build_owned_service", legacy_builder)
    root = service_file.parent / "lab-data"
    root.mkdir()
    service = wiring.build_service(root)
    service.store.close()


@pytest.fixture(params=["evidence", "lab"])
def policy_startup(request, service_file):
    data_root = service_file.parent / "data"
    data_root.mkdir()
    if request.param == "evidence":
        import_root = service_file.parent / "documents"
        import_root.mkdir()
        provisioning = _evidence_toml(data_root, import_root)

        def start(policy_toml):
            service_file.write_text(policy_toml + provisioning, encoding="utf-8")
            config = wiring.load_evidence_config(data_root)
            assert config is not None
            return config

        return start

    request.getfixturevalue("lab_startup")
    cleanup = ExitStack()
    request.addfinalizer(cleanup.close)

    def start(policy_toml):
        service_file.write_text(policy_toml, encoding="utf-8")
        root = data_root / ("configured" if policy_toml else "baseline")
        root.mkdir()
        service = wiring.build_service(root)
        cleanup.callback(service.store.close)
        return service

    return start


def test_nc1_startup_rejects_approval_over_configured_ttl(policy_startup):
    change = {"author_id": "author", "namespace": "notes", "changes": [], "expected_revisions": {}}

    def canonicalize(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")

    digest = sha256(b"cognia.review.v1\n" + canonicalize(change)).hexdigest()
    approval = {
        "proposal_digest": digest, "reviewer_id": "reviewer", "decision": "APPROVE",
        "policy_epoch": 7, "signature": b"fixture-signature", "expires_at": "2026-12-29T00:00:00Z",
        "issued_at": "2026-12-21T00:00:00Z",
    }

    def review(service):
        return getattr(service, "validate_review", validate_review)(
            change, approval, {}, now=NOW, canonicalize=canonicalize, verify=Mock(return_value=True),
        )

    assert review(policy_startup("")) == digest
    configured = policy_startup("[policy]\napproval_ttl_max_seconds = 3600\n")
    with pytest.raises(ValueError, match="^APPROVAL_TTL_EXCEEDED$"):
        review(configured)


_OMIT = object()
_TTL_CAP = "[policy]\napproval_ttl_max_seconds = {}\n"


@pytest.mark.parametrize("toml, override, expected", [
    pytest.param(_TTL_CAP.format(3600), _OMIT, "APPROVAL_TTL_EXCEEDED", id="omitted"),
    pytest.param(_TTL_CAP.format(3600), None, "APPROVAL_TTL_EXCEEDED", id="explicit-none"),
    pytest.param(_TTL_CAP.format(3600), 10**9, "APPROVAL_TTL_EXCEEDED", id="larger-override"),
    pytest.param(_TTL_CAP.format(691200), 3600, "APPROVAL_TTL_EXCEEDED", id="smaller-override"),
    *[
        pytest.param(_TTL_CAP.format(3600), bad, "NONCANONICAL", id=f"invalid-{name}")
        for name, bad in [("zero", 0), ("negative", -1), ("bool", True), ("float", 1.5), ("str", "3600")]
    ],
    pytest.param("", _OMIT, None, id="uncapped-omitted"),
    pytest.param("", 3600, "APPROVAL_TTL_EXCEEDED", id="uncapped-override"),
])
def test_nd3_bound_review_cap_only_tightens(policy_startup, toml, override, expected):
    change = {"author_id": "author", "namespace": "notes", "changes": [], "expected_revisions": {}}

    def canonicalize(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")

    digest = sha256(b"cognia.review.v1\n" + canonicalize(change)).hexdigest()
    approval = {
        "proposal_digest": digest, "reviewer_id": "reviewer", "decision": "APPROVE",
        "policy_epoch": 7, "signature": b"fixture-signature", "expires_at": "2026-12-29T00:00:00Z",
        "issued_at": "2026-12-21T00:00:00Z",
    }
    extra = {} if override is _OMIT else {"max_approval_ttl_seconds": override}
    service = policy_startup(toml)

    def review():
        return getattr(service, "validate_review", validate_review)(
            change, approval, {}, now=NOW, canonicalize=canonicalize, verify=Mock(return_value=True), **extra,
        )

    if expected is None:
        assert review() == digest
    else:
        with pytest.raises(ValueError, match=f"^{expected}$"):
            review()


def test_nc1_startup_blocks_wiki_move_under_configured_cooldown(policy_startup):
    def plan(service):
        return getattr(service, "plan_wiki_maintenance", plan_wiki_maintenance)(
            {"policy": None, "exceptions": "policy"}, {"exceptions": 3010},
            cooldown_active=set(), now=NOW,
            last_moved_at={"exceptions": NOW - timedelta(seconds=604_800)},
        )

    baseline = plan(policy_startup(""))
    assert tuple(proposal.node_id for proposal in baseline.proposals) == ("exceptions",)
    configured = plan(policy_startup("[policy]\nwiki_cooldown_seconds = 604801\n"))
    assert configured.blocked_cooldown_nodes == ("exceptions",)
    assert configured.proposals == ()


def test_nc1_service_start_rejects_invalid_service_file(service_file):
    service_file.write_text("[slo]\nquery_fanout_cap = 0\n", encoding="utf-8")
    with pytest.raises(PolicyConfigError) as error:
        wiring.build_service(service_file.parent / "data")
    assert error.value.code == "OUT_OF_RANGE"


@pytest.mark.parametrize("resolved_only", [False, True], ids=["given-path", "resolved-path"])
def test_build_service_rejects_config_in_data_root(tmp_path, monkeypatch, resolved_only):
    root = tmp_path / "data"
    root.mkdir()
    service_file = root / "service.toml"
    service_file.write_text("[policy]\n", encoding="utf-8")
    given = service_file
    if resolved_only:
        outside = tmp_path / "outside"
        outside.mkdir()
        given = outside / ".." / root.name / service_file.name
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(given))
    prepare = Mock(side_effect=AssertionError("data-root preparation preceded config-location validation"))
    monkeypatch.setattr(wiring, "prepare_data_root", prepare)

    with pytest.raises(PolicyConfigError) as error:
        wiring.build_service(root)
    assert error.value.code == "CONFIG_LOCATION"
    prepare.assert_not_called()
    assert list(root.iterdir()) == [service_file]
    assert wiring.load_evidence_config(root) is None


def test_build_service_normalizes_parent_segments_before_config_location_check(tmp_path, monkeypatch):
    root = tmp_path / "data"
    root.mkdir()
    given = root / ".." / "config" / "service.toml"
    monkeypatch.setenv("COGNIA_SERVICE_CONFIG", str(given))
    marker = RuntimeError("reached data root preparation")
    prepare = Mock(side_effect=marker)
    monkeypatch.setattr(wiring, "prepare_data_root", prepare)

    with pytest.raises(RuntimeError, match="reached data root preparation"):
        wiring.build_service(root)
    prepare.assert_called_once()
    assert ".." not in str(prepare.call_args.args[0])


def test_evidence_malformed_toml_raises(service_file):
    data_root = service_file.parent / "data"
    assert wiring.load_evidence_config(data_root) is None
    service_file.write_text("[policy\n", encoding="utf-8")

    with pytest.raises(PolicyConfigError) as error:
        wiring.load_evidence_config(data_root)
    assert error.value.code == "INVALID_CONFIG_SYNTAX"
    assert not data_root.exists()
