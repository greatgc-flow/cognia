"""Lab contract freeze tests (Execution Plan Rev.3 §4.3, §4.8; UI17, UI20, UI21)."""
import pytest
from pydantic import ValidationError

from cognia.contracts import lab as c


# --- job lifecycle (§4.8 job transition candidate) ---------------------------------

ALLOWED = {
    ("PLANNED", "QUEUED"), ("PLANNED", "CANCELLED"),
    ("QUEUED", "RUNNING"), ("QUEUED", "CANCELLED"),
    ("RUNNING", "SUCCEEDED"), ("RUNNING", "FAILED"), ("RUNNING", "CANCEL_REQUESTED"), ("RUNNING", "INTERRUPTED"),
    ("CANCEL_REQUESTED", "CANCELLED"), ("CANCEL_REQUESTED", "INTERRUPTED"),
    ("INTERRUPTED", "FAILED"),
}


def test_job_transition_table_is_exact():
    states = [s.value for s in c.JobState]
    assert states == ["PLANNED", "QUEUED", "RUNNING", "CANCEL_REQUESTED", "SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"]
    for a in states:
        for b in states:
            assert c.transition_allowed(c.JobState(a), c.JobState(b)) == ((a, b) in ALLOWED), (a, b)


def test_terminal_states_are_immutable():
    for s in (c.JobState.SUCCEEDED, c.JobState.FAILED, c.JobState.CANCELLED):
        assert s.terminal
        assert not any(c.transition_allowed(s, t) for t in c.JobState)
    assert not c.JobState.INTERRUPTED.terminal  # may become FAILED or be retried as a new attempt


# --- repo references ----------------------------------------------------------------

@pytest.mark.parametrize("rid", ["Qwen/Qwen3-1.7B", "unsloth/Qwen4-35B-A3B-GGUF", "intfloat/multilingual-e5-small", "gpt2"])
def test_repo_ref_accepts_hub_ids(rid):
    assert c.RepoRef(kind="model", repo_id=rid).repo_id == rid


@pytest.mark.parametrize("rid", ["../etc/passwd", "a/b/c", "a/../b", "/abs", "C:\\example", "a b/c", "", "a/" + "x" * 200, "-a/b", "a/b."])
def test_repo_ref_rejects_unsafe_ids(rid):
    with pytest.raises(ValidationError):
        c.RepoRef(kind="model", repo_id=rid)


def test_commit_must_be_40_hex():
    c.RepoRef(kind="model", repo_id="a/b", revision="main")
    pinned = c.PinnedRepo(kind="model", repo_id="a/b", commit="0" * 40)
    assert pinned.commit == "0" * 40
    with pytest.raises(ValidationError):
        c.PinnedRepo(kind="model", repo_id="a/b", commit="main")


# --- plans and consent (UI17) --------------------------------------------------------

def _plan(**kw):
    base = dict(
        repo=c.PinnedRepo(kind="model", repo_id="a/b", commit="1" * 40),
        files=[c.PlannedFile(path="model-00001-of-00002.gguf", size=10, sha256="a" * 64, digest_source="upstream"),
               c.PlannedFile(path="model-00002-of-00002.gguf", size=20, sha256=None, digest_source="none")],
        license="apache-2.0", gated=False, cached_bytes=10, engine="llama.cpp", adapter_version="1",
    )
    base.update(kw)
    return c.DownloadPlan(**base)


def test_plan_digest_is_stable_and_binds_contents():
    p = _plan()
    assert p.total_bytes == 30 and p.new_bytes == 20
    assert p.plan_digest == _plan().plan_digest
    assert len(p.plan_digest) == 64
    # any change in revision, files, license or size invalidates consent
    assert _plan(license="mit").plan_digest != p.plan_digest
    assert _plan(repo=c.PinnedRepo(kind="model", repo_id="a/b", commit="2" * 40)).plan_digest != p.plan_digest
    assert _plan(files=p.files[:1]).plan_digest != p.plan_digest


def test_plan_rejects_unsafe_file_paths():
    for bad in ["../x.gguf", "/x.gguf", "a/../../x", "C:/example/x.gguf", "a\\b.gguf"]:
        with pytest.raises(ValidationError):
            c.PlannedFile(path=bad, size=1, sha256=None, digest_source="none")


def test_models_forbid_extra_fields():
    with pytest.raises(ValidationError):
        c.RepoRef(kind="model", repo_id="a/b", actor="root")


# --- run spec (UI21) -----------------------------------------------------------------

def _spec(**kw):
    base = dict(
        task="retrieval", profiles=["p1", "p2"],
        dataset=c.SampleManifest(repo=c.PinnedRepo(kind="dataset", repo_id="d/x", commit="3" * 40),
                                 config="ko", split="dev", seed=7, row_ids=["r1", "r2"], field_map={"query": "q"}),
        prompt_version="v1", seed=7, max_output_tokens=64, evaluator="recall@k:v1",
        network_policy="offline",
    )
    base.update(kw)
    return c.RunSpec(**base)


def test_run_spec_digest_changes_with_any_axis():
    s = _spec()
    assert s.spec_digest == _spec().spec_digest
    for change in (dict(seed=8), dict(profiles=["p1"]), dict(evaluator="ndcg:v1"), dict(prompt_version="v2")):
        assert _spec(**change).spec_digest != s.spec_digest, change


def test_sample_manifest_hash_binds_row_ids_and_seed():
    m = _spec().dataset
    body = m.model_dump(exclude={"sample_digest"})
    assert m.sample_digest != c.SampleManifest(**{**body, "row_ids": ["r2", "r1"]}).sample_digest
    assert m.sample_digest != c.SampleManifest(**{**body, "seed": 8}).sample_digest


def test_case_result_requires_reason_unless_pass():
    c.CaseResult(case_id="r1", status="PASS")
    with pytest.raises(ValidationError):
        c.CaseResult(case_id="r1", status="NOT_RUN")
    c.CaseResult(case_id="r1", status="NOT_RUN", reason="provider unavailable")


# --- errors ---------------------------------------------------------------------------

def test_error_info_shape():
    e = c.ErrorInfo(code="INSUFFICIENT_DISK", stage="plan", retryable=False, message="Need 5 GiB", action="Free space")
    assert e.model_dump()["code"] == "INSUFFICIENT_DISK"
    with pytest.raises(ValidationError):
        c.ErrorInfo(code="lower_case", stage="plan", retryable=False, message="x")


def test_dumped_contracts_round_trip_and_reject_tampered_digest():
    p = _plan()
    data = p.model_dump(mode="json")
    assert c.DownloadPlan.model_validate(data) == p
    data["plan_digest"] = "f" * 64
    with pytest.raises(ValidationError):
        c.DownloadPlan.model_validate(data)
    s = _spec()
    assert c.RunSpec.model_validate_json(s.model_dump_json()).spec_digest == s.spec_digest
