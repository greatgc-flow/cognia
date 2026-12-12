"""Lab use-case facade (Execution Plan Rev.3 §4.3-4.5, §4.8): UI01-UI03, UI06, UI07, UI17, UI20."""
import threading

import pytest

from cognia.contracts import lab as c
from cognia.testing.fakes import (
    FakeCatalog, FakeHostProbe, FakeInstaller, InMemoryJobStore, build_fake_service,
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
    r = build_fake_service(tmp_path).inspect("acme/evil-card")
    assert "<script>" in r.card["description"]  # kept verbatim; rendering is the client's inert job
    assert set(r.card) <= {"license", "gated", "tags", "pipeline_tag", "description"}


@pytest.mark.parametrize("bad", [
    "https://evil.example/acme/x", "http://huggingface.co/acme/x", "https://huggingface.co.evil.com/a/b",
    "file:///etc/passwd", "../../etc/passwd", "acme/../x", "https://user:pw@huggingface.co/a/b", "a b/c", "",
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
    assert [f.path for f in plan.files] == ["README.md", "tiny-Q4_K_M.gguf"]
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
    out = []
    ts = [threading.Thread(target=lambda: out.append(_install(svc, plan, "same-key"))) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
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
    replay = list(svc.chat_events(r.job_id, after=1))
    assert replay[0].seq == 2  # reconnect resumes strictly after last seen seq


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
