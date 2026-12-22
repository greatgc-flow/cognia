from cognia.contracts.lab import GpuInfo, HostCapabilities, JobState, ResourceRequest
from cognia.runtime.admission import Verdict, ResourceAdmission

GiB = 1 << 30


def caps(ram_total=32, ram_free=24, disk=100, vram=12, vram_free=12, gpus=True):
    g = (GpuInfo(index=0, name="RTX", vram_total_bytes=vram * GiB, vram_free_bytes=vram_free * GiB, backend="cuda"),) if gpus else ()
    return HostCapabilities(os="x", python="3", cpu_logical=8, ram_total_bytes=ram_total * GiB,
                            ram_free_bytes=ram_free * GiB, disk_free_bytes=disk * GiB, gpus=g)


def req(ram=0, vram=0, disk=0, excl=False):
    return ResourceRequest(ram_bytes=ram * GiB, vram_bytes=vram * GiB, disk_bytes=disk * GiB, gpu_exclusive=excl)


def test_ui19_admit_when_fits():
    d = ResourceAdmission(caps()).admit("j1", req(ram=4, vram=6, disk=10))
    assert d.verdict == Verdict.ADMIT and d.error is None


def test_ui19_reject_impossible_codes():
    a = ResourceAdmission(caps())
    for r, c in ((req(ram=33), "INSUFFICIENT_MEMORY"), (req(vram=13), "INSUFFICIENT_VRAM")):
        d = a.admit("j", r)
        assert d.verdict == Verdict.REJECT and d.error.code == c and d.error.retryable is False


def test_fu10_disk_reject_is_retryable():
    d = ResourceAdmission(caps()).admit("j", req(disk=101))
    assert d.verdict == Verdict.REJECT and d.error.code == "INSUFFICIENT_DISK"
    assert d.error.retryable is True
    assert d.error.action is not None and "try again" in d.error.action.lower()


def test_ui19_reject_vram_without_gpu():
    d = ResourceAdmission(caps(gpus=False)).admit("j", req(vram=1))
    assert d.verdict == Verdict.REJECT and d.error.code == "INSUFFICIENT_VRAM"


def test_ui19_queue_on_contention_then_admit_after_release():
    a = ResourceAdmission(caps())
    assert a.admit("j1", req(vram=8)).verdict == Verdict.ADMIT
    d = a.admit("j2", req(vram=8))
    assert d.verdict == Verdict.QUEUE and d.error.code == "INSUFFICIENT_VRAM" and d.error.retryable
    a.release("j1")
    assert a.admit("j2", req(vram=8)).verdict == Verdict.ADMIT


def test_ui19_queue_disk_and_ram():
    a = ResourceAdmission(caps())
    a.admit("j1", req(ram=20, disk=80))
    assert a.admit("j2", req(ram=10)).error.code == "INSUFFICIENT_MEMORY"
    assert a.admit("j3", req(disk=30)).error.code == "INSUFFICIENT_DISK"


def test_fu10_reprobe_when_idle_admits_after_memory_frees():
    seen = iter((caps(ram_free=4), caps(ram_free=24)))

    def probe():
        return next(seen)

    a = ResourceAdmission(probe(), probe=probe)
    assert a.admit("j", req(ram=8)).verdict == Verdict.REJECT
    a.refresh()
    assert a.admit("j", req(ram=8)).verdict == Verdict.ADMIT


def test_fu10_no_reprobe_while_held():
    count = [0]

    def probe():
        count[0] += 1
        return caps()

    a = ResourceAdmission(probe(), probe=probe)
    assert a.admit("j1", req(ram=1)).verdict == Verdict.ADMIT
    before = count[0]
    a.refresh()
    assert count[0] == before
    a.release("j1")
    a.refresh()
    assert count[0] == before + 1


def test_fu10_reprobe_without_gpu_keeps_known_gpu():
    a = ResourceAdmission(caps(), probe=lambda: caps(ram_free=4, gpus=False))
    a.refresh()
    assert a.admit("j", req(ram=8)).verdict == Verdict.REJECT
    assert a.admit("j", req(vram=8, excl=True)).verdict == Verdict.ADMIT


def test_fu10_failed_reprobe_keeps_snapshot():
    def probe():
        raise OSError("disk usage is unavailable")

    a = ResourceAdmission(caps(), probe=probe)
    a.refresh()
    assert a.admit("j", req(ram=8, vram=8)).verdict == Verdict.ADMIT


def test_fu10_lease_taken_during_probe_keeps_snapshot():
    def probe():
        assert a.admit("j1", req(ram=1)).verdict == Verdict.ADMIT
        return caps(ram_free=1)

    a = ResourceAdmission(caps(), probe=probe)
    a.refresh()
    assert a.admit("j2", req(ram=8)).verdict == Verdict.ADMIT


def test_ui19_reject_retryable_when_request_exceeds_free_snapshot():
    for admission, request, code in (
        (ResourceAdmission(caps(ram_free=4)), req(ram=8), "INSUFFICIENT_MEMORY"),
        (ResourceAdmission(caps(vram_free=4)), req(vram=8), "INSUFFICIENT_VRAM"),
    ):
        first = admission.admit("j", request)
        assert first.verdict == Verdict.REJECT
        assert first.error is not None and first.error.code == code
        assert first.error.retryable is True
        assert first.error.action is not None
        assert "try again" in first.error.action.lower() and "restart" not in first.error.action.lower()
        again = admission.admit("j", request)
        assert again.verdict == Verdict.REJECT and again.error == first.error
        assert not admission.leased("j")


def test_ui19_queue_when_request_fits_snapshot_but_not_free_minus_held():
    a = ResourceAdmission(caps(ram_free=10, vram_free=10))
    assert a.admit("j1", req(ram=8, vram=8)).verdict == Verdict.ADMIT
    d = a.admit("j2", req(ram=8))
    assert d.verdict == Verdict.QUEUE and d.error is not None and d.error.retryable
    d = a.admit("j3", req(vram=8))
    assert d.verdict == Verdict.QUEUE and d.error is not None and d.error.code == "INSUFFICIENT_VRAM"


def test_ui19_gpu_exclusive_serializes():
    a = ResourceAdmission(caps())
    assert a.admit("j1", req(vram=1, excl=True)).verdict == Verdict.ADMIT
    assert a.admit("j2", req(vram=1)).verdict == Verdict.QUEUE
    assert a.admit("j3", req(excl=True)).verdict == Verdict.QUEUE
    a.release("j1")
    assert a.admit("j4", req(vram=1)).verdict == Verdict.ADMIT
    assert a.admit("j5", req(excl=True)).verdict == Verdict.QUEUE  # j4 uses the GPU
    assert a.admit("j6", req(ram=1)).verdict == Verdict.ADMIT  # CPU-only never blocked


def test_ui19_admit_is_idempotent_per_job():
    a = ResourceAdmission(caps())
    a.admit("j1", req(vram=8))
    assert a.admit("j1", req(vram=8)).verdict == Verdict.ADMIT
    assert a.leased("j1") and len(a.active_leases()) == 1


def test_ui19_release_on_terminal_states():
    from cognia.contracts.lab import JobKind, JobReceipt
    a = ResourceAdmission(caps())
    for i, st in enumerate((JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED, JobState.INTERRUPTED)):
        a.admit(f"j{i}", req(vram=1))
        rc = JobReceipt(job_id=f"j{i}", attempt=1, kind=JobKind.LOAD, state=st, fence=1,
                        idempotency_key="k", created_at="t", updated_at="t")
        a.on_state(rc)
        assert not a.leased(f"j{i}")
    a.admit("r", req(vram=1))
    a.on_state(JobReceipt(job_id="r", attempt=1, kind=JobKind.LOAD, state=JobState.RUNNING, fence=1,
                          idempotency_key="k", created_at="t", updated_at="t"))
    assert a.leased("r")
