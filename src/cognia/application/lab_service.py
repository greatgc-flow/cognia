"""LabService: the single use-case facade for WebUI, CLI, SDK and later MCP.

Views never touch SQL, downloads, the filesystem or inference; they call this class. The job store is
the authority for job state; worker threads only act under the fence they claimed.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Iterator

from cognia.application.models import (
    DoctorCheck, DoctorReport, InspectResult, ModelEntry, PlanSelection, VariantInfo,
)
from cognia.application.ports import EngineRegistry, Installer, Planner
from cognia.application.redact import redact, redact_info
from cognia.application.refs import parse_ref
from cognia.contracts.lab import (
    ArtifactRegistry, ChatMessage, Compatibility, DownloadPlan, ErrorInfo, GenerateEvent, HostProbe,
    HubCatalog, InstalledArtifact, JobKind, JobReceipt, JobState, JobStore, LabError, LoadedModel,
    ModelProfile, PlannedFile, RepoRef, ResourceRequest, SamplingParams, StaleFenceError,
)

log = logging.getLogger("cognia.lab")

MIN_FREE_DISK = 1 << 30
DISK_RESERVE = 256 << 20
_CARD_KEYS = ("license", "gated", "tags", "pipeline_tag", "description")
_SHARD = re.compile(r"-\d{5}-of-\d{5}(?=\.gguf$)", re.I)
_QUANT = re.compile(r"(?i)(?<![A-Za-z0-9])((?:IQ|Q)\d[A-Za-z0-9_]*|BF16|F16|F32)(?![A-Za-z0-9])")
_QUANT_PREF = ("Q4_K_M", "Q4_K_S", "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0")
_MAX_LOGS = 20


def _err(code: str, stage: str, message: str, action: str | None = None, retryable: bool = False) -> LabError:
    return LabError(ErrorInfo(code=code, stage=stage, retryable=retryable, message=message, action=action))


def _safe_card(card: dict) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k in _CARD_KEYS:
        v = card.get(k)
        if v is None:
            continue
        if k == "tags":
            out[k] = [redact(str(t))[:80] for t in list(v)[:30]]
        elif k == "gated":
            out[k] = bool(v)
        else:
            out[k] = redact(str(v))[:2000]
    return out


def _guard(fn):
    """Redact secrets from any LabError that leaves the service."""
    def wrapper(*a, **kw):
        try:
            return fn(*a, **kw)
        except LabError as e:
            raise LabError(redact_info(e.info)) from None
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


class _ChatLog:
    def __init__(self) -> None:
        self.events: list[GenerateEvent] = []
        self.finished = False
        self.cond = threading.Condition()

    def add(self, ev: GenerateEvent) -> None:
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    def finish(self) -> None:
        with self.cond:
            self.finished = True
            self.cond.notify_all()


class _StoreCancel:
    def __init__(self, store: JobStore, job_id: str) -> None:
        self._store, self._job = store, job_id

    def cancelled(self) -> bool:
        return self._store.get(self._job).state in (JobState.CANCEL_REQUESTED, JobState.CANCELLED)


class LabService:
    def __init__(self, *, catalog: HubCatalog, planner: Planner, installer: Installer, registry: ArtifactRegistry,
                 jobs: JobStore, engines: EngineRegistry, host: HostProbe, data_root: Path | str) -> None:
        self.catalog, self.planner, self.installer, self.registry = catalog, planner, installer, registry
        self.store, self.engines, self.host, self.data_root = jobs, engines, host, Path(data_root)
        self._lock = threading.RLock()
        self._plans: dict[str, DownloadPlan] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._logs: dict[str, _ChatLog] = {}
        self._loaded: tuple[ModelProfile, LoadedModel] | None = None
        self._active_chat: str | None = None

    # ---- doctor --------------------------------------------------------------------
    def doctor(self) -> DoctorReport:
        h = self.host.probe()
        engines = {k: v for k, v in h.engines.items() if v != "missing"}
        checks = [
            DoctorCheck(id="engine", ok=bool(engines),
                        message=("Inference engine available: " + ", ".join(sorted(engines))) if engines
                        else "No inference engine is installed.",
                        action=None if engines else "Install an engine (for example llama.cpp) and run doctor again."),
            DoctorCheck(id="disk", ok=h.disk_free_bytes >= MIN_FREE_DISK,
                        message=f"{h.disk_free_bytes} bytes free at the data root.",
                        action=None if h.disk_free_bytes >= MIN_FREE_DISK
                        else "Free at least 1 GiB or choose another data root."),
            DoctorCheck(id="memory", ok=h.ram_free_bytes > 0,
                        message=f"{h.ram_free_bytes} of {h.ram_total_bytes} RAM bytes free."),
            DoctorCheck(id="network", ok=True,
                        message="Online." if h.online else "Offline or not probed; only cached models can be used."),
        ]
        ready = all(c.ok for c in checks)
        return DoctorReport(ready=ready, host=h, checks=tuple(checks))

    def disk_free_bytes(self) -> int:
        return self.host.probe().disk_free_bytes

    # ---- inspect / plan ------------------------------------------------------------
    def _variants(self, files: list[PlannedFile], card: dict) -> tuple[VariantInfo, ...]:
        groups: dict[str, list[PlannedFile]] = {}
        gguf = [f for f in files if f.path.lower().endswith(".gguf")]
        if gguf:
            aux = [f for f in files if not f.path.lower().endswith(".gguf")]
            for f in gguf:
                stem = _SHARD.sub("", f.path.rsplit("/", 1)[-1])[:-5]
                m = _QUANT.search(stem)
                groups.setdefault((m.group(1) if m else stem).upper(), []).append(f)
            groups = {k: sorted(v + aux, key=lambda f: f.path) for k, v in groups.items()}
        elif files:
            groups["default"] = sorted(files, key=lambda f: f.path)
        out = []
        for vid, fs in sorted(groups.items()):
            out.append(VariantInfo(variant_id=vid, label=vid, files=tuple(fs), total_bytes=sum(f.size for f in fs),
                                   compatibility=self._compat(fs, card)))
        supported = [v for v in out if v.compatibility.status == "SUPPORTED"]
        pick = None
        if supported:
            pref = [v for q in _QUANT_PREF for v in supported if v.variant_id == q]
            pick = (pref or sorted(supported, key=lambda v: v.total_bytes))[0].variant_id
        return tuple(v.model_copy(update={"recommended": v.variant_id == pick}) for v in out)

    def _compat(self, files: list[PlannedFile], card: dict) -> Compatibility:
        results = [e.compatibility(files, card) for e in self.engines.all()]
        for r in results:
            if r.status == "SUPPORTED":
                return r
        return results[0] if results else Compatibility(status="UNKNOWN", reasons=("No inference engine registered.",))

    @_guard
    def inspect(self, ref_text: str) -> InspectResult:
        ref = parse_ref(ref_text)
        pinned = self.catalog.resolve(ref)
        files = self.catalog.list_files(pinned)
        card = _safe_card(self.catalog.card(pinned))
        variants = self._variants(files, card)
        chosen = next((v for v in variants if v.recommended), variants[0] if variants else None)
        compat = chosen.compatibility if chosen else Compatibility(status="UNKNOWN", reasons=("No files.",))
        return InspectResult(ref=ref, repo=pinned, card=card, variants=variants, compatibility=compat)

    @_guard
    def plan(self, ref_text: str, selection: PlanSelection | None = None) -> DownloadPlan:
        sel = selection or PlanSelection()
        info = self.inspect(ref_text)
        if sel.files is not None:
            known = {f.path: f for v in info.variants for f in v.files}
            bad = [p for p in sel.files if p not in known]
            if bad:
                raise _err("BAD_REQUEST", "plan", "Selected files are not part of this repository revision.")
            paths = list(sel.files)
            compat = self._compat([known[p] for p in paths], info.card)
        else:
            if sel.variant:
                v = next((x for x in info.variants if x.variant_id == sel.variant), None)
                if v is None:
                    raise _err("BAD_REQUEST", "plan", "Unknown variant.", "Inspect the model and choose a listed variant.")
            else:
                v = next((x for x in info.variants if x.recommended), None)
            if v is None or v.compatibility.status != "SUPPORTED":
                why = "; ".join((v.compatibility if v else info.compatibility).reasons) or "No compatible engine."
                raise _err("UNSUPPORTED", "plan", f"No supported variant: {why}"[:1900],
                           "Pick a model in a supported format (for example GGUF) or install a matching engine.")
            paths, compat = [f.path for f in v.files], v.compatibility
        if compat.status != "SUPPORTED":
            raise _err("UNSUPPORTED", "plan", "Selection is not supported by any installed engine.")
        pinned_ref = RepoRef(kind=info.repo.kind, repo_id=info.repo.repo_id, revision=info.repo.commit)
        plan = self.planner(self.catalog, pinned_ref, paths=paths, engine=compat.engine)
        with self._lock:
            self._plans[plan.plan_digest] = plan
        return plan

    def get_plan(self, plan_digest: str) -> DownloadPlan:
        with self._lock:
            plan = self._plans.get(plan_digest)
        if plan is None:
            raise _err("STALE_CONSENT", "install", "This plan is unknown or expired.", "Preview the download again.")
        return plan

    # ---- install -------------------------------------------------------------------
    @_guard
    def install(self, plan: DownloadPlan, consent_digest: str, idempotency_key: str) -> JobReceipt:
        if consent_digest != plan.plan_digest:
            raise _err("STALE_CONSENT", "install", "Confirmation does not match the current plan.",
                       "Preview the download again and confirm the new plan.")
        if not idempotency_key or len(idempotency_key) > 128:
            raise _err("BAD_REQUEST", "install", "A bounded idempotency key is required.")
        engine = self.engines.get(plan.engine) if plan.engine != "none" else None
        if plan.engine == "none":
            raise _err("UNSUPPORTED", "install", "No engine supports this plan.")
        if engine is None or engine.version() is None:
            raise _err("ENGINE_MISSING", "install", f"Engine {plan.engine} is not installed.",
                       f"Install {plan.engine}, then run doctor.")
        free = self.disk_free_bytes()
        if plan.new_bytes + DISK_RESERVE > free:
            raise _err("INSUFFICIENT_DISK", "install",
                       f"Needs {plan.new_bytes + DISK_RESERVE} bytes incl. reserve, {free} free.",
                       "Free disk space or choose a smaller variant.")
        receipt = self.store.submit(
            JobKind.DOWNLOAD, idempotency_key,
            {"plan_digest": plan.plan_digest, "plan": plan.model_dump(mode="json")},
            ResourceRequest(disk_bytes=plan.new_bytes, network=True),
        )
        with self._lock:
            if receipt.job_id not in self._threads and receipt.state in (JobState.PLANNED, JobState.QUEUED):
                t = threading.Thread(target=self._run_install, args=(receipt.job_id, plan), daemon=True,
                                     name=f"install-{receipt.job_id}")
                self._threads[receipt.job_id] = t
                t.start()
        return receipt

    def _run_install(self, job_id: str, plan: DownloadPlan) -> None:
        try:
            fence = self.store.claim(job_id).fence
        except LabError:
            return  # cancelled before start or already owned elsewhere
        cancel = _StoreCancel(self.store, job_id)

        def progress(stage: str, done: int, total: int | None) -> None:
            try:
                self.store.update(job_id, fence, stage=stage, progress_bytes=done, total_bytes=total)
            except LabError:
                pass

        try:
            artifact = self.installer.install(plan, progress, cancel)
            if cancel.cancelled():
                self._finish(job_id, fence, JobState.CANCELLED)
                return
            self.registry.register(artifact)
            try:
                self.store.transition(job_id, fence, JobState.SUCCEEDED, result_ref=artifact.artifact_id)
            except LabError:  # lost the race with a cancel: no half-registered artifact
                self.registry.remove(artifact.artifact_id)
        except StaleFenceError:
            return
        except LabError as e:
            state = JobState.CANCELLED if e.info.code == "CANCELLED" else JobState.FAILED
            self._finish(job_id, fence, state, redact_info(e.info) if state is JobState.FAILED else None)
        except Exception as e:  # noqa: BLE001 - never leak details to clients
            log.error("install job %s failed: %s", job_id, type(e).__name__)
            self._finish(job_id, fence, JobState.FAILED, ErrorInfo(
                code="INTERNAL", stage="install", retryable=False, message="Unexpected internal error."))

    def _finish(self, job_id: str, fence: int, state: JobState, error: ErrorInfo | None = None) -> None:
        try:
            self.store.transition(job_id, fence, state, error=error)
        except LabError:
            pass

    # ---- jobs ----------------------------------------------------------------------
    def jobs(self, *, active_only: bool = False) -> list[JobReceipt]:
        return self.store.list(active_only=active_only)

    @_guard
    def job(self, job_id: str) -> JobReceipt:
        return self.store.get(job_id)

    @_guard
    def cancel(self, job_id: str) -> JobReceipt:
        return self.store.request_cancel(job_id)

    def wait(self, job_id: str, timeout: float = 10.0) -> JobReceipt:
        end = time.monotonic() + timeout
        while True:
            r = self.store.get(job_id)
            if r.state.terminal or r.state is JobState.INTERRUPTED:
                return r
            if time.monotonic() > end:
                raise TimeoutError(job_id)
            time.sleep(0.005)

    def wait_idle(self, timeout: float = 10.0) -> None:
        with self._lock:
            threads = list(self._threads.values())
        for t in threads:
            t.join(timeout)

    # ---- models --------------------------------------------------------------------
    def list_models(self) -> list[ModelEntry]:
        loaded = self._loaded[0] if self._loaded else None
        return [ModelEntry(artifact=a, loaded=bool(loaded and loaded.artifact_id == a.artifact_id),
                           profile_id=loaded.profile_id if loaded and loaded.artifact_id == a.artifact_id else None)
                for a in self.registry.list()]

    def default_profile(self, artifact_id: str) -> ModelProfile:
        art = self.registry.get(artifact_id)
        files = [PlannedFile(path=f.path, size=f.size, sha256=f.sha256, digest_source=f.digest_source, role=f.role)
                 for f in art.files]
        compat = self._compat(files, {})
        if compat.status != "SUPPORTED":
            raise _err("UNSUPPORTED", "load", "No installed engine supports this model.",
                       "Install a matching engine or choose another model.")
        gg = sorted(f.path for f in art.files if f.path.lower().endswith(".gguf"))
        slug = re.sub(r"[^a-z0-9._-]+", "-", art.repo.repo_id.lower()).strip("-.") or "model"
        pid = f"{slug[:60]}-{hashlib.sha256(artifact_id.encode()).hexdigest()[:8]}"
        return ModelProfile(profile_id=pid, artifact_id=artifact_id, engine=compat.engine,
                            entry_file=gg[0] if gg else None)

    @_guard
    def load_default(self, artifact_id: str) -> ModelProfile:
        profile = self.default_profile(artifact_id)
        self.load(profile)
        return profile

    @_guard
    def load(self, profile: ModelProfile) -> LoadedModel:
        artifact = self.registry.get(profile.artifact_id)
        engine = self.engines.get(profile.engine)
        if engine is None or engine.version() is None:
            raise _err("ENGINE_MISSING", "load", f"Engine {profile.engine} is not installed.",
                       f"Install {profile.engine}, then run doctor.")
        with self._lock:
            if self._active_chat:
                raise _err("BUSY", "load", "A generation is running.", "Stop it first.")
            if self._loaded:
                if self._loaded[0].profile_id == profile.profile_id:
                    return self._loaded[1]
                self._unload_locked()
            model = engine.load(profile, artifact)
            self._loaded = (profile, model)
            return model

    def _unload_locked(self) -> None:
        if self._loaded:
            profile, model = self._loaded
            eng = self.engines.get(profile.engine)
            self._loaded = None
            if eng:
                eng.unload(model)

    @_guard
    def unload(self) -> None:
        with self._lock:
            if self._active_chat:
                raise _err("BUSY", "unload", "A generation is running.", "Stop it first.")
            self._unload_locked()

    @_guard
    def remove(self, artifact_id: str) -> None:
        with self._lock:
            in_use = frozenset({self._loaded[0].artifact_id}) if self._loaded else frozenset()
        self.registry.remove(artifact_id, in_use=in_use)

    # ---- chat ----------------------------------------------------------------------
    @_guard
    def start_chat(self, profile_id: str | None, messages: list[ChatMessage], params: SamplingParams | None,
                   idempotency_key: str | None = None) -> JobReceipt:
        with self._lock:
            if not self._loaded or (profile_id and self._loaded[0].profile_id != profile_id):
                raise _err("MISSING_ARTIFACT", "generate", "That model is not loaded.", "Select and load a model first.")
            if not messages:
                raise _err("BAD_REQUEST", "generate", "At least one message is required.")
            profile, model = self._loaded
            sampling = params or profile.params
            key = idempotency_key or uuid.uuid4().hex
            digest = hashlib.sha256("\x00".join(f"{m.role}:{m.content}" for m in messages).encode()).hexdigest()
            receipt = self.store.submit(  # prompts stay in memory; only a digest is durable
                JobKind.GENERATE, key,
                {"profile_id": profile.profile_id, "messages_sha256": digest, "params": sampling.model_dump(mode="json")},
                ResourceRequest(gpu_exclusive=True))
            if receipt.job_id in self._logs:
                return receipt
            if self._active_chat:
                self.store.request_cancel(receipt.job_id)
                raise _err("BUSY", "generate", "Another generation is running.", "Wait or stop it first.", True)
            log_ = self._logs[receipt.job_id] = _ChatLog()
            self._active_chat = receipt.job_id
            for old in [j for j, lg in self._logs.items() if lg.finished][:-_MAX_LOGS]:
                del self._logs[old]
            t = threading.Thread(target=self._run_chat, args=(receipt.job_id, profile, model, list(messages), sampling, log_),
                                 daemon=True, name=f"chat-{receipt.job_id}")
            self._threads[receipt.job_id] = t
            t.start()
        return receipt

    def _run_chat(self, job_id, profile, model, messages, params, log_: _ChatLog) -> None:
        seq = 0

        def emit(ev: GenerateEvent) -> None:
            nonlocal seq
            log_.add(ev.model_copy(update={"seq": seq}))
            seq += 1

        fence = None
        terminal: JobState | None = None
        error: ErrorInfo | None = None
        try:
            fence = self.store.claim(job_id).fence
            cancel = _StoreCancel(self.store, job_id)
            engine = self.engines.get(profile.engine)
            finished_ok = False
            for ev in engine.generate(model, messages, params, cancel):
                if ev.type == "error" and ev.error:
                    error = redact_info(ev.error)
                    ev = ev.model_copy(update={"error": error})
                emit(ev)
                finished_ok = finished_ok or ev.type == "done"
                if ev.type in ("done", "error"):
                    break
            if cancel.cancelled():
                terminal = JobState.CANCELLED
                if not finished_ok and error is None:
                    emit(GenerateEvent(seq=0, type="error", error=ErrorInfo(
                        code="CANCELLED", stage="generate", retryable=False, message="Generation stopped.")))
            elif error:
                terminal = JobState.FAILED
            else:
                if not finished_ok:
                    emit(GenerateEvent(seq=0, type="done"))
                terminal = JobState.SUCCEEDED
        except LabError as e:
            error = redact_info(e.info)
            terminal = JobState.FAILED
            emit(GenerateEvent(seq=0, type="error", error=error))
        except Exception as e:  # noqa: BLE001
            log.error("chat job %s failed: %s", job_id, type(e).__name__)
            error = ErrorInfo(code="INTERNAL", stage="generate", retryable=False, message="Unexpected internal error.")
            terminal = JobState.FAILED
            emit(GenerateEvent(seq=0, type="error", error=error))
        finally:
            if fence is not None and terminal is not None:
                self._finish(job_id, fence, terminal, error if terminal is JobState.FAILED else None)
            with self._lock:
                if self._active_chat == job_id:
                    self._active_chat = None
            log_.finish()

    def chat_events(self, job_id: str, after: int = -1, timeout: float = 120.0) -> Iterator[GenerateEvent]:
        with self._lock:
            log_ = self._logs.get(job_id)
        if log_ is None:
            raise _err("NOT_FOUND", "generate", "Unknown or expired chat job.")
        nxt = after + 1
        end = time.monotonic() + timeout
        while True:
            with log_.cond:
                while nxt >= len(log_.events) and not log_.finished:
                    left = end - time.monotonic()
                    if left <= 0:
                        return
                    log_.cond.wait(min(left, 1.0))
                batch = log_.events[nxt:]
                done = log_.finished
            for ev in batch:
                yield ev
                nxt = ev.seq + 1
            if done and nxt >= len(log_.events):
                return

    def chat(self, profile_id: str | None, messages: list[ChatMessage], params: SamplingParams | None = None
             ) -> Iterator[GenerateEvent]:
        r = self.start_chat(profile_id, messages, params)
        yield from self.chat_events(r.job_id)
