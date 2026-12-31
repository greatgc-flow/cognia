"""Lab use-case facade (Execution Plan Rev.3 §4.3-4.5, §4.8): UI01-UI03, UI06, UI07, UI17, UI20."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from cognia.contracts import lab as c
from cognia.testing.fakes import (
    FakeCatalog, FakeEngine, FakeHostProbe, FakeInstaller, InMemoryJobStore, build_fake_service,
)

TINY = "acme/tiny-gguf"


def _plan(svc, ref=TINY, variant=None):
    return svc.plan(ref, svc_selection(variant))


def svc_selection(variant):
    from cognia.application.models import PlanSelection
    return PlanSelection(variant=variant)


def _install(svc, plan, key="k1"):
    return svc.install(plan, plan.plan_digest, key)


def test_fakes_satisfy_contract_ports(tmp_path):
    assert isinstance(InMemoryJobStore(), c.JobStore)
    assert isinstance(FakeCatalog(), c.HubCatalog)
    assert isinstance(FakeHostProbe(), c.HostProbe)


def test_fake_job_store_idempotency_and_conflict():
    s = InMemoryJobStore()
    a = s.submit(c.JobKind.DOWNLOAD, "k", {"x": 1}, c.ResourceRequest())
    b = s.submit(c.JobKind.DOWNLOAD, "k", {"x": 1}, c.ResourceRequest())
    assert a.job_id == b.job_id
    with pytest.raises(c.LabError) as e:
        s.submit(c.JobKind.DOWNLOAD, "k", {"x": 2}, c.ResourceRequest())
    assert e.value.info.code == "CONFLICT"


def test_ui01_doctor_shows_host_state_and_remediation(tmp_path):
    ok = build_fake_service(tmp_path).doctor()
    assert ok.ready and ok.host.cpu_logical > 0
    bad = build_fake_service(tmp_path, host=FakeHostProbe(engines={"llama.cpp": "missing"}, disk_free_bytes=10)).doctor()
    assert not bad.ready
    failing = [x for x in bad.checks if not x.ok]
    assert failing and all(x.action for x in failing)
    assert {x.id for x in failing} >= {"engine", "disk"}


def test_inspect_variants_and_recommended(tmp_path):
    svc = build_fake_service(tmp_path)
    r = svc.inspect(TINY)
    assert r.repo.commit == FakeCatalog.commit_for(TINY)
    ids = [v.variant_id for v in r.variants]
    assert ids == ["Q4_K_M", "Q8_0"]
    assert [v.recommended for v in r.variants] == [True, False]
    assert all(v.compatibility.status == "SUPPORTED" for v in r.variants)
    # same variant equals URL and id
    assert svc.inspect(f"https://huggingface.co/{TINY}").repo == r.repo


def test_inspect_unsupported_format_is_first_class(tmp_path):
    r = build_fake_service(tmp_path).inspect("acme/safetensors-model")
    assert r.compatibility.status == "UNSUPPORTED" and r.compatibility.reasons
    assert not any(v.recommended for v in r.variants)


def test_inspect_card_text_is_passed_as_data_and_bounded(tmp_path):
    from cognia.application.lab_service import _safe_card
    r = build_fake_service(tmp_path).inspect("acme/evil-card")
    assert "onerror" in r.card["license"]  # kept verbatim; rendering is the client's inert job
    assert set(r.card) <= {"license", "gated", "tags", "pipeline_tag"}
    hostile = "<script>alert(1)</script>"
    assert _safe_card({"description": hostile})["description"] == hostile  # free text still passes as data


@pytest.mark.parametrize("bad", [
    "https://evil.example/acme/x", "http://huggingface.co/acme/x", "https://huggingface.co.evil.com/a/b",
    "file:///etc/passwd", "../../etc/passwd", "acme/../x", "https://user:pw" + "@huggingface.co/a/b", "a b/c", "",
])
def test_ui02_malicious_ref_rejected_before_egress(tmp_path, bad):
    svc = build_fake_service(tmp_path)
    with pytest.raises(c.LabError) as e:
        svc.inspect(bad)
    assert e.value.info.code == "INVALID_REF"
    assert svc.catalog.calls == []


def test_ui03_plan_preview_is_exact_and_cancel_downloads_nothing(tmp_path):
    svc = build_fake_service(tmp_path)
    plan = _plan(svc)
    assert [f.path for f in plan.files] == ["tiny-Q4_K_M.gguf"]
    assert plan.total_bytes == sum(f.size for f in plan.files) and plan.new_bytes == plan.total_bytes
    assert plan.license == "apache-2.0" and plan.engine == "llama.cpp"
    assert svc.installer.calls == [] and svc.jobs() == []  # previewing/cancelling the dialog = no job, no bytes
    assert svc.get_plan(plan.plan_digest) == plan


def test_plan_explicit_variant_and_unsupported(tmp_path):
    svc = build_fake_service(tmp_path)
    assert any(f.path == "tiny-Q8_0.gguf" for f in _plan(svc, variant="Q8_0").files)
    with pytest.raises(c.LabError) as e:
        _plan(svc, "acme/safetensors-model")
    assert e.value.info.code == "UNSUPPORTED"


def test_ui17_stale_or_unknown_consent_rejected_no_install(tmp_path):
    svc = build_fake_service(tmp_path)
    plan = _plan(svc)
    with pytest.raises(c.LabError) as e:
        svc.install(plan, "0" * 64, "k")
    assert e.value.info.code == "STALE_CONSENT"
    svc.catalog.bump_revision(TINY)
    new_plan = _plan(svc)
    assert new_plan.plan_digest != plan.plan_digest
    with pytest.raises(c.LabError):
        svc.install(new_plan, plan.plan_digest, "k2")  # consent for the old plan
    svc.wait_idle()
    assert svc.installer.calls == []
    with pytest.raises(c.LabError) as e:
        svc.get_plan("f" * 64)
    assert e.value.info.code == "STALE_CONSENT"


def test_install_succeeds_registers_artifact_and_reports_bytes(tmp_path):
    svc = build_fake_service(tmp_path)
    plan = _plan(svc)
    receipt = _install(svc, plan)
    done = svc.wait(receipt.job_id)
    assert done.state == c.JobState.SUCCEEDED and done.result_ref
    assert done.progress_bytes == plan.total_bytes and done.total_bytes == plan.total_bytes
    models = svc.list_models()
    assert [m.artifact.artifact_id for m in models] == [done.result_ref] and not models[0].loaded


def test_ui20_double_click_install_returns_same_receipt_and_runs_once(tmp_path):
    svc = build_fake_service(tmp_path)
    plan = _plan(svc)
    barrier = threading.Barrier(6)

    def submit():
        barrier.wait(timeout=5)
        return _install(svc, plan, "same-key")

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(submit) for _ in range(6)]
        out = [future.result(timeout=5) for future in futures]
    assert len(out) == 6
    assert len({r.job_id for r in out}) == 1
    svc.wait(out[0].job_id)
    assert len(svc.installer.calls) == 1 and len(svc.jobs()) == 1
    assert _install(svc, plan, "same-key").job_id == out[0].job_id  # reconnect/late click
    svc.wait_idle()
    assert len(svc.installer.calls) == 1


def test_ui20_same_key_different_plan_conflicts(tmp_path):
    svc = build_fake_service(tmp_path)
    _install(svc, _plan(svc), "k")
    with pytest.raises(c.LabError) as e:
        _install(svc, _plan(svc, variant="Q8_0"), "k")
    assert e.value.info.code == "CONFLICT"
    svc.wait_idle()


def test_ui06_cancel_then_late_completion_cannot_overwrite(tmp_path):
    gate = threading.Event()
    svc = build_fake_service(tmp_path, installer=FakeInstaller(tmp_path, gate=gate, honor_cancel=False))
    receipt = _install(svc, _plan(svc))
    svc.installer.started.wait(5)
    assert svc.job(receipt.job_id).state == c.JobState.RUNNING
    assert svc.cancel(receipt.job_id).state == c.JobState.CANCEL_REQUESTED
    gate.set()  # late completion arrives after the cancel request
    final = svc.wait(receipt.job_id)
    assert final.state == c.JobState.CANCELLED and final.result_ref is None
    assert svc.list_models() == []
    assert svc.cancel(receipt.job_id).state == c.JobState.CANCELLED  # terminal is immutable


def test_ui06_job_view_is_reproducible_from_store(tmp_path):
    svc = build_fake_service(tmp_path)
    r = _install(svc, _plan(svc))
    svc.wait(r.job_id)
    assert [j.job_id for j in svc.jobs()] == [r.job_id] and svc.job(r.job_id).seq > 0


def test_ui07_actionable_errors(tmp_path):
    svc = build_fake_service(tmp_path)
    with pytest.raises(c.LabError) as e:
        svc.inspect("acme/gated-model")
    assert e.value.info.code == "GATED" and e.value.info.action
    with pytest.raises(c.LabError) as e:
        svc.inspect("acme/missing")
    assert e.value.info.code == "NOT_FOUND"
    small = build_fake_service(tmp_path, host=FakeHostProbe(disk_free_bytes=1000))
    with pytest.raises(c.LabError) as e:
        _install(small, _plan(small))
    assert e.value.info.code == "INSUFFICIENT_DISK" and e.value.info.action
    noeng = build_fake_service(tmp_path, host=FakeHostProbe(engines={"llama.cpp": "missing"}), engine_version=None)
    with pytest.raises(c.LabError) as e:
        _install(noeng, _plan(noeng))
    assert e.value.info.code == "ENGINE_MISSING" and e.value.info.action


def test_ui07_no_secret_in_job_error(tmp_path):
    secret = "hf_" + "A1b2C3d4E5" * 3
    svc = build_fake_service(tmp_path, installer=FakeInstaller(tmp_path, fail_with=RuntimeError(f"boom token={secret}")))
    done = svc.wait(_install(svc, _plan(svc)).job_id)
    assert done.state == c.JobState.FAILED and done.error.code == "INTERNAL"
    assert secret not in done.model_dump_json() and "boom" not in done.model_dump_json()


def test_ui07_secret_in_lab_error_message_is_redacted(tmp_path):
    secret = "hf_" + "Z9y8X7w6V5" * 3
    cat = FakeCatalog(fail_resolve=c.LabError(c.ErrorInfo(code="UPSTREAM_ERROR", stage="inspect", retryable=True,
                                                          message=f"401 Authorization: Bearer {secret}")))
    svc = build_fake_service(tmp_path, catalog=cat)
    with pytest.raises(c.LabError) as e:
        svc.inspect(TINY)
    assert secret not in e.value.info.message


def _ready_model(svc):
    done = svc.wait(_install(svc, _plan(svc)).job_id)
    return svc.load_default(done.result_ref)


def test_load_chat_stream_monotonic_and_usage(tmp_path):
    svc = build_fake_service(tmp_path)
    profile = _ready_model(svc)
    assert svc.list_models()[0].loaded
    msgs = [c.ChatMessage(role="user", content="hello there")]
    events = list(svc.chat(profile.profile_id, msgs, None))
    assert [e.seq for e in events] == list(range(len(events)))
    assert events[-1].type == "done" and any(e.type == "usage" for e in events)
    text = "".join(e.text for e in events if e.type == "delta")
    assert "hello there" in text


def test_chat_without_loaded_model_is_actionable_error(tmp_path):
    svc = build_fake_service(tmp_path)
    with pytest.raises(c.LabError) as e:
        list(svc.chat("nope", [c.ChatMessage(role="user", content="x")], None))
    assert e.value.info.code == "MISSING_ARTIFACT" and e.value.info.action


def test_chat_stop_and_replay_by_job_id(tmp_path):
    svc = build_fake_service(tmp_path)
    profile = _ready_model(svc)
    msgs = [c.ChatMessage(role="user", content=" ".join(["w"] * 400))]
    r = svc.start_chat(profile.profile_id, msgs, None, "chat-1")
    assert svc.start_chat(profile.profile_id, msgs, None, "chat-1").job_id == r.job_id
    it = svc.chat_events(r.job_id)
    next(it)
    svc.cancel(r.job_id)
    rest = list(it)
    assert rest[-1].type in ("done", "error")
    assert svc.wait(r.job_id).state == c.JobState.CANCELLED
    replay = list(svc.chat_events(r.job_id, after=0))  # a cancel may leave only one delta and the end
    assert replay[0].seq == 1  # reconnect resumes strictly after last seen seq


def test_unload_and_remove_rules(tmp_path):
    svc = build_fake_service(tmp_path)
    profile = _ready_model(svc)
    aid = svc.list_models()[0].artifact.artifact_id
    with pytest.raises(c.LabError) as e:
        svc.remove(aid)
    assert e.value.info.code == "IN_USE"
    svc.unload()
    assert not svc.list_models()[0].loaded
    svc.remove(aid)
    assert svc.list_models() == [] and profile.artifact_id == aid


class CancelAtTransition(InMemoryJobStore):
    cancel_on = None

    def transition(self, job_id, fence, dst, **kwargs):
        if dst is self.cancel_on:
            self.request_cancel(job_id)
        return super().transition(job_id, fence, dst, **kwargs)


@pytest.mark.parametrize("shared", [False, True])
def test_finding_01_install_cancellation_at_publication(tmp_path, shared):
    from cognia.application.ports import StagedInstall

    class StagingInstaller(FakeInstaller):
        def install(self, plan, progress, cancel):
            staged = super().install(plan, progress, cancel)
            owned = tmp_path / f"attempt-{len(self.calls)}"
            owned.write_text("staged", encoding="utf-8")
            return StagedInstall(staged.artifact, owned.unlink)

    store = CancelAtTransition()
    svc = build_fake_service(tmp_path, store=store, installer=StagingInstaller(tmp_path))
    plan = _plan(svc)
    if shared:
        previous = svc.wait(_install(svc, plan, "winner").job_id)
        original = svc.registry.get(previous.result_ref)
        svc.registry.set_pinned(original.artifact_id, True)
    store.cancel_on = c.JobState.SUCCEEDED
    losing = _install(svc, plan, "loser")
    svc.wait_idle()
    assert svc.job(losing.job_id).state is c.JobState.CANCELLED
    assert svc.registry.list() == ([original.model_copy(update={"pinned": True})] if shared else [])
    assert [path.name for path in tmp_path.iterdir()] == (["attempt-1"] if shared else [])


@pytest.mark.parametrize("engine_error", [False, True])
def test_finding_02_chat_terminal_event_follows_fenced_receipt(tmp_path, engine_error, monkeypatch):
    from cognia.application.lab_service import _ChatLog

    store = CancelAtTransition()
    engine = FakeEngine()
    svc = build_fake_service(tmp_path, store=store, engine=engine)
    profile = _ready_model(svc)
    if engine_error:
        def generate(*args):
            raise RuntimeError("engine failure")
        engine.generate = generate
    add = _ChatLog.add
    states = []

    def observe(log, event):
        if event.type in ("done", "error"):
            states.append(svc.jobs()[0].state)
        add(log, event)

    monkeypatch.setattr(_ChatLog, "add", observe)
    store.cancel_on = c.JobState.FAILED if engine_error else c.JobState.SUCCEEDED
    receipt = svc.start_chat(profile.profile_id, [c.ChatMessage(role="user", content="hi")], None)
    events = list(svc.chat_events(receipt.job_id))
    assert svc.job(receipt.job_id).state is c.JobState.CANCELLED
    assert events[-1].type == "error" and events[-1].error.code == "CANCELLED"
    assert all(event.type != "done" for event in events)
    assert states == [c.JobState.CANCELLED]


def test_finding_03_chat_idempotency_hash_preserves_message_boundaries(tmp_path):
    svc = build_fake_service(tmp_path)
    profile = _ready_model(svc)
    one = [c.ChatMessage(role="user", content="hi\x00assistant:bye")]
    two = [c.ChatMessage(role="user", content="hi"), c.ChatMessage(role="assistant", content="bye")]
    svc.start_chat(profile.profile_id, one, None, "key")
    with pytest.raises(c.LabError) as exc:
        svc.start_chat(profile.profile_id, two, None, "key")
    assert exc.value.info.code == "CONFLICT"
    svc.wait_idle()


def test_finding_04_chat_replay_after_eviction_and_unload(tmp_path, monkeypatch):
    monkeypatch.setattr("cognia.application.lab_service._MAX_LOGS", 1)
    svc = build_fake_service(tmp_path, engine=FakeEngine(token_delay=0))
    profile = _ready_model(svc)
    messages = [c.ChatMessage(role="user", content="hi")]
    first = svc.start_chat(None, messages, None, "first")
    svc.wait_idle()
    for key in ("second", "third"):
        svc.start_chat(profile.profile_id, messages, None, key)
        svc.wait_idle()
    assert first.job_id not in svc._logs
    replay = svc.start_chat(None, messages, None, "first")
    assert replay.state is c.JobState.SUCCEEDED and replay.job_id == first.job_id
    assert first.job_id not in svc._logs
    svc.unload()
    assert svc.start_chat(None, messages, None, "first") == replay
    assert [event.type for event in svc.chat_events(first.job_id)] == ["done"]
    resumed = list(svc.chat_events(first.job_id, after=2))
    assert len(resumed) == 1 and resumed[0].type == "done" and resumed[0].seq > 2


def test_finding_04_chat_busy_leaves_key_available(tmp_path):
    gate = threading.Event()
    engine = FakeEngine()

    def generate(*args):
        assert gate.wait(5)
        yield c.GenerateEvent(seq=0, type="done")

    engine.generate = generate
    svc = build_fake_service(tmp_path, engine=engine)
    profile = _ready_model(svc)
    messages = [c.ChatMessage(role="user", content="hi")]
    svc.start_chat(profile.profile_id, messages, None, "running")
    try:
        with pytest.raises(c.LabError) as exc:
            svc.start_chat(profile.profile_id, messages, None, "retry")
        assert exc.value.info.code == "BUSY"
        assert len(svc.jobs()) == 2
    finally:
        gate.set()
        svc.wait_idle()
    retried = svc.start_chat(profile.profile_id, messages, None, "retry")
    assert svc.wait(retried.job_id).state is c.JobState.SUCCEEDED


def test_finding_05_install_replay_precedes_admission(tmp_path):
    engine = FakeEngine()
    host = FakeHostProbe()
    svc = build_fake_service(tmp_path, engine=engine, host=host)
    plan = _plan(svc)
    done = svc.wait(_install(svc, plan).job_id)
    engine._version = None
    host.disk = 0
    restarted = build_fake_service(tmp_path, engine=engine, host=host, store=svc.store)
    assert restarted.install_confirmed(plan.plan_digest, plan.plan_digest, "k1") == done
    assert _install(restarted, plan) == done
    assert restarted.installer.calls == []


def test_finding_05_install_replay_resumes_an_unclaimed_reservation(tmp_path):
    svc = build_fake_service(tmp_path)
    plan = _plan(svc)
    queued = svc.store.submit_download(
        "queued", {"plan_digest": plan.plan_digest, "plan": plan.model_dump(mode="json")},
        disk_bytes=plan.new_bytes, disk_budget=svc.disk_free_bytes(),
    )
    restarted = build_fake_service(tmp_path, store=svc.store)
    assert restarted.install_confirmed(plan.plan_digest, plan.plan_digest, "queued") == queued
    assert restarted.wait(queued.job_id, timeout=1).state is c.JobState.SUCCEEDED


def test_finding_04_chat_replay_resumes_an_unclaimed_receipt(tmp_path):
    svc = build_fake_service(tmp_path)
    profile = _ready_model(svc)
    messages = [c.ChatMessage(role="user", content="hi")]
    digest = c.canonical_digest([message.model_dump(mode="json") for message in messages])
    queued = svc.store.submit(c.JobKind.GENERATE, "queued", {
        "profile_id": profile.profile_id, "messages_sha256": digest, "params": profile.params.model_dump(mode="json"),
    }, c.ResourceRequest(gpu_exclusive=True))
    assert svc.start_chat(None, messages, None, "queued") == queued
    assert svc.wait(queued.job_id, timeout=1).state is c.JobState.SUCCEEDED


def test_finding_05_active_installs_reserve_disk(tmp_path):
    from cognia.application.lab_service import DISK_RESERVE

    gate = threading.Event()
    host = FakeHostProbe()
    svc = build_fake_service(tmp_path, host=host, installer=FakeInstaller(tmp_path, gate=gate))
    plan = _plan(svc)
    host.disk = DISK_RESERVE + plan.new_bytes
    first = _install(svc, plan, "first")
    try:
        with pytest.raises(c.LabError) as exc:
            _install(svc, plan, "next")
        assert exc.value.info.code == "INSUFFICIENT_DISK"
        assert len(svc.jobs()) == 1
    finally:
        gate.set()
        svc.wait_idle()
    assert svc.job(first.job_id).state is c.JobState.SUCCEEDED
    assert svc.wait(_install(svc, plan, "next").job_id).state is c.JobState.SUCCEEDED


@pytest.mark.parametrize("entry_file", ["../outside.gguf", "unregistered.gguf", "C:/example/outside.gguf", None])
def test_finding_06_load_requires_registered_entry_file(tmp_path, entry_file):
    engine = FakeEngine()
    svc = build_fake_service(tmp_path, engine=engine)
    done = svc.wait(_install(svc, _plan(svc)).job_id)
    profile = svc.default_profile(done.result_ref).model_copy(update={"entry_file": entry_file})
    with pytest.raises(c.LabError) as exc:
        svc.load(profile)
    assert exc.value.info.code == "UNSAFE_PATH"
    assert engine.loaded == []


def test_finding_06_remove_holds_lock_through_registry_deletion(tmp_path, monkeypatch):
    svc = build_fake_service(tmp_path)
    done = svc.wait(_install(svc, _plan(svc)).job_id)
    remove = svc.registry.remove
    paused, release, load_entered = threading.Event(), threading.Event(), threading.Event()
    lookup = svc.registry.get

    def remove_paused(*args, **kwargs):
        paused.set()
        assert release.wait(5)
        return remove(*args, **kwargs)

    def observe_lookup(*args, **kwargs):
        load_entered.set()
        return lookup(*args, **kwargs)

    monkeypatch.setattr(svc.registry, "remove", remove_paused)
    monkeypatch.setattr(svc.registry, "get", observe_lookup)
    with ThreadPoolExecutor(max_workers=2) as pool:
        removal = pool.submit(svc.remove, done.result_ref)
        try:
            assert paused.wait(5)
            loading = pool.submit(svc.load_default, done.result_ref)
            assert not load_entered.wait(0.2)
        finally:
            release.set()
        removal.result(timeout=5)
        with pytest.raises(c.LabError) as exc:
            loading.result(timeout=5)
        assert exc.value.info.code == "NOT_FOUND"


@pytest.mark.parametrize("url", [
    "https://[invalid/acme/tiny-gguf", "https://huggingface.co:invalid/acme/tiny-gguf",
    "https://huggingface.co:0/acme/tiny-gguf", "https://huggingface.co//acme/tiny-gguf",
    "https://huggingface.co/acme/tiny-gguf/extra", "https://huggingface.co/acme/tiny-gguf/tree/main/extra",
    "https://huggingface.co/acme/tiny-gguf/blob/main/../README.md",
])
def test_ui02_finding_11_validates_entire_url_before_catalog(tmp_path, url):
    svc = build_fake_service(tmp_path)
    with pytest.raises(c.LabError) as exc:
        svc.inspect(url)
    assert exc.value.info.code == "INVALID_REF" and svc.catalog.calls == []


@pytest.mark.parametrize("other_key", ["source", "unrelated-attempt"])
def test_finding_13_retry_key_cannot_rewrite_lineage(other_key):
    store = InMemoryJobStore()

    def failed(key):
        job = store.submit(c.JobKind.DOWNLOAD, key, {"x": 1}, c.ResourceRequest())
        running = store.claim(job.job_id)
        return store.transition(job.job_id, running.fence, c.JobState.FAILED)

    source = failed("source")
    other = failed("other")
    unrelated = store.retry(other.job_id, "unrelated-attempt")
    with pytest.raises(c.LabError) as exc:
        store.retry(source.job_id, other_key)
    assert exc.value.info.code == "CONFLICT"
    assert store.get(source.job_id) == source and store.get(unrelated.job_id) == unrelated
    retry = store.retry(source.job_id, "retry")
    running = store.claim(retry.job_id)
    done = store.transition(retry.job_id, running.fence, c.JobState.SUCCEEDED)
    assert store.retry(source.job_id, "retry") == done


def test_finding_13_claim_records_queued_before_running():
    class TracedStore(InMemoryJobStore):
        def _put(self, receipt, **updates):
            assert c.transition_allowed(receipt.state, updates["state"])
            return super()._put(receipt, **updates)

    store = TracedStore()
    planned = store.submit(c.JobKind.DOWNLOAD, "key", {}, c.ResourceRequest())
    running = store.claim(planned.job_id)
    assert running.state is c.JobState.RUNNING and running.seq == planned.seq + 2


class _StubApi:  # every field HfHubCatalog.card reads
    def repo_info(self, repo_id, repo_type=None, revision=None):
        from types import SimpleNamespace
        return SimpleNamespace(sha="a" * 40, card_data={"license": "mit", "pipeline_tag": "text-generation",
                               "library_name": "gguf"}, gated=False, pipeline_tag="text-generation",
                               tags=["gguf"], library_name="gguf")


def _ui_keys(card):
    from cognia.application import lab_service
    return set(lab_service._safe_card(card))


def _extra_fake_keys(fake, real):
    out = {}
    for rid in fake.repos:
        p = c.PinnedRepo(kind="model", repo_id=rid, commit="a" * 40)
        extra = _ui_keys(fake.card(p)) - _ui_keys(real.card(p))
        if extra:
            out[rid] = sorted(extra)
    return out


def test_g1_card_keys_match_real(monkeypatch):
    from cognia.lab.artifacts import hub
    monkeypatch.setattr(hub.constants, "HF_HUB_OFFLINE", False)
    real = hub.HfHubCatalog(_StubApi())

    class _Planted(FakeCatalog):  # NC-14: the control must fire
        def card(self, repo):
            return {**super().card(repo), "description": "x"}

    assert _extra_fake_keys(_Planted(), real)
    assert _extra_fake_keys(FakeCatalog(), real) == {}, "fake card shows keys the real adapter never supplies"
