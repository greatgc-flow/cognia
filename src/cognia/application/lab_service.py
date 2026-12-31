"""LabService: the single use-case facade for WebUI, CLI, SDK and later MCP.

Views never touch SQL, downloads, the filesystem or inference; they call this class. The job store is
the authority for job state; worker threads only act under the fence they claimed.
"""
from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
import time
import uuid
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Iterator

from cognia.application.models import (
    DoctorCheck, DoctorReport, InspectResult, ModelEntry, PlanSelection, VariantInfo,
)
from cognia.application.ports import AdmissionJobStore, EngineRegistry, Installer, InstallRegistry, Planner
from cognia.application.redact import StreamRedactor, redact, redact_info, redact_json
from cognia.application.refs import parse_ref
from cognia.contracts.lab import (
    ChatMessage, Compatibility, DownloadPlan, ErrorInfo, GenerateEvent, HostProbe,
    HubCatalog, InstalledArtifact, JobKind, JobReceipt, JobState, JobStore, LabError, LoadedModel,
    ModelProfile, PlannedFile, RepoRef, ResourceRequest, SamplingParams, StaleFenceError,
    canonical_digest, check_relative_path,
)
from cognia.lab.artifacts.planner import discover_variants
from cognia.lab.engines._common import requires_projector

log = logging.getLogger("cognia.lab")

MIN_FREE_DISK = 1 << 30
DISK_RESERVE = 256 << 20
_CARD_KEYS = ("license", "gated", "tags", "pipeline_tag", "description")
_QUANT_PREF = ("Q4_K_M", "Q4_K_S", "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0")
_REPAIR_HINT = ("The runtime may be missing or damaged: run the install command (--install-runtime), "
                "which repairs it.")
_MAX_LOGS = 20
_UNCLAIMED = (JobState.PLANNED, JobState.QUEUED)
_END_RETRY_SECONDS = 0.1
_TRANSIENT_SQLITE = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


class UnwrittenEnd(Exception):
    """The end of a claimed job could not be written: what to write, and the fence that may write it."""

    def __init__(self, fence: int, state: JobState, error: ErrorInfo | None) -> None:
        super().__init__(fence, state, error)
        self.fence, self.state, self.error = fence, state, error


def unexpected_end(cause: Exception) -> ErrorInfo:
    transient = (isinstance(cause, sqlite3.OperationalError)
                 and getattr(cause, "sqlite_errorcode", 0) & 0xFF in _TRANSIENT_SQLITE)
    return ErrorInfo(code="INTERNAL", stage="install", retryable=transient, message="Unexpected internal error.",
                     action="Preview and confirm the install again.")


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
    def __init__(self, store: JobStore, job_id: str, fence: int) -> None:
        self._store, self._job, self._fence = store, job_id, fence

    def cancelled(self) -> bool:
        job = self._store.get(self._job)
        return job.fence != self._fence or job.state is not JobState.RUNNING


class LabService:
    def __init__(self, *, catalog: HubCatalog, planner: Planner, installer: Installer, registry: InstallRegistry,
                 jobs: AdmissionJobStore, engines: EngineRegistry, host: HostProbe, data_root: Path | str) -> None:
        self.catalog, self.planner, self.installer, self.registry = catalog, planner, installer, registry
        self.store, self.engines, self.host, self.data_root = jobs, engines, host, Path(data_root)
        self._lock = threading.RLock()
        self._plans: dict[str, DownloadPlan] = {}
        self._threads: dict[str, threading.Thread] = {}
        self._logs: dict[str, _ChatLog] = {}
        self._loaded: tuple[ModelProfile, LoadedModel] | None = None
        self._unload_failed = False  # True after one failed engine unload of _loaded
        self._active_chat: str | None = None

    # ---- doctor --------------------------------------------------------------------
    def doctor(self) -> DoctorReport:
        h = self.host.probe()
        engines = {k: v for k, v in h.engines.items() if v != "missing"}
        checks = [
            DoctorCheck(id="engine", ok=bool(engines),
                        message=("Inference engine available: " + ", ".join(sorted(engines))) if engines
                        else "No inference engine is installed.",
                        action=None if engines else "Install an engine (for example llama.cpp) and run doctor again. "
                        + _REPAIR_HINT),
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
        if any(f.path.lower().endswith(".gguf") for f in files):
            # The planner's grouping is the only one: inspect and plan see the same file set (H2-1).
            found = [v for v in discover_variants(files, requires_mmproj=requires_projector(card))
                     if v.key.startswith("gguf:")]

            def stem(v) -> str:
                return PurePosixPath(v.key[5:].split(":")[0]).name.upper()

            quants = Counter(v.quantization for v in found if v.quantization)
            stems = Counter(stem(v) for v in found)

            def variant_id(v) -> str:
                if v.quantization and quants[v.quantization] == 1:
                    return v.quantization
                if not v.quantization and stems[stem(v)] == 1:
                    return stem(v)  # the old id of an unlabeled file
                return v.key

            for v in found:
                groups[variant_id(v)] = sorted(v.files, key=lambda f: f.path)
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
    def _install_replay(self, plan_digest: str, consent_digest: str, key: str) -> JobReceipt | None:
        if consent_digest != plan_digest:
            raise _err("STALE_CONSENT", "install", "Confirmation does not match the current plan.",
                       "Preview the download again and confirm the new plan.")
        if not key or len(key) > 128:
            raise _err("BAD_REQUEST", "install", "A bounded idempotency key is required.")
        receipt = self.store.find_by_key(key)
        if receipt and (receipt.kind is not JobKind.DOWNLOAD
                        or self.store.request(receipt.job_id).get("plan_digest") != plan_digest):
            raise _err("CONFLICT", "install", "Idempotency key reused with a different request.",
                       "Use a new idempotency key.")
        return receipt

    @_guard
    def install_confirmed(self, plan_digest: str, consent_digest: str, idempotency_key: str) -> JobReceipt:
        return self._install_confirmed(plan_digest, consent_digest, idempotency_key)

    @_guard
    def install(self, plan: DownloadPlan, consent_digest: str, idempotency_key: str) -> JobReceipt:
        return self._install_confirmed(plan.plan_digest, consent_digest, idempotency_key, plan)

    def _install_confirmed(self, plan_digest: str, consent_digest: str, idempotency_key: str,
                           plan: DownloadPlan | None = None) -> JobReceipt:
        with self._lock:
            replay = self._install_replay(plan_digest, consent_digest, idempotency_key)
            if replay is not None:
                if replay.state in _UNCLAIMED and not self._has_worker(replay.job_id):
                    saved_plan = DownloadPlan.model_validate(self.store.request(replay.job_id)["plan"])
                    self._start_install_worker(replay, saved_plan)
                return replay
            if plan is None:
                plan = self.get_plan(plan_digest)
            if plan.engine == "none":
                raise _err("UNSUPPORTED", "install", "No engine supports this plan.")
            engine = self.engines.get(plan.engine)
            if engine is None or engine.version() is None:
                raise _err("ENGINE_MISSING", "install", f"Engine {plan.engine} is not installed.",
                           f"Install {plan.engine}, then run doctor. {_REPAIR_HINT}")
            receipt = self.store.submit_download(
                idempotency_key, {"plan_digest": plan.plan_digest, "plan": plan.model_dump(mode="json")},
                disk_bytes=plan.new_bytes, disk_budget=self.disk_free_bytes() - DISK_RESERVE,
            )
            if receipt.state in _UNCLAIMED and not self._has_worker(receipt.job_id):
                self._start_install_worker(receipt, plan)
            return receipt

    def _start_install_worker(self, receipt: JobReceipt, plan: DownloadPlan) -> None:
        thread = threading.Thread(target=self._install_worker, args=(receipt.job_id, plan), daemon=True,
                                  name=f"install-{receipt.job_id}")
        thread.start()
        self._threads[receipt.job_id] = thread

    def _has_worker(self, job_id: str) -> bool:
        thread = self._threads.get(job_id)
        return thread is not None and thread.is_alive()

    def _install_worker(self, job_id: str, plan: DownloadPlan) -> None:
        """Run the install; end its job only with a fence claimed here."""
        fence = None
        try:
            try:
                fence = self.store.claim(job_id).fence
            except LabError:
                return  # cancelled or rejected before start, or owned elsewhere
            self._run_install(job_id, plan, fence)
        except Exception as exc:  # a job write raised; nothing else would end this job
            log.error("install job %s stopped: %s", job_id, type(exc.__cause__ or exc).__name__)
            self._end_after_failure(job_id, fence, exc)

    def _end_after_failure(self, job_id: str, fence: int | None, cause: Exception) -> None:
        """Try once more to end the job; failing that, free what it holds and leave it to a replay or restart."""
        if isinstance(cause, UnwrittenEnd):
            fence, state, error = cause.fence, cause.state, cause.error
        else:
            state, error = JobState.FAILED, unexpected_end(cause)
        try:
            time.sleep(_END_RETRY_SECONDS)
            if fence is None:
                try:
                    fence = self._claim_to_end(job_id).fence
                except LabError:
                    return
            self._finish(job_id, fence, state, error)
        except Exception as exc:
            log.error("install job %s could not be ended: %s", job_id, type(exc.__cause__ or exc).__name__)
            if fence is not None:
                self._release_job(job_id)

    def _claim_to_end(self, job_id: str) -> JobReceipt:
        return self.store.claim(job_id)

    def _release_job(self, job_id: str) -> None:
        """Free what the store holds for a job that this service can no longer end."""

    def _run_install(self, job_id: str, plan: DownloadPlan, fence: int) -> None:
        cancel = _StoreCancel(self.store, job_id, fence)

        def progress(stage: str, done: int, total: int | None) -> None:
            try:
                self.store.update(job_id, fence, stage=stage, progress_bytes=done, total_bytes=total)
            except LabError:
                pass

        try:
            staged = self.installer.install(plan, progress, cancel)
            adopted = False
            try:
                with self._lock:
                    current = self.store.get(job_id)
                    if current.fence != fence or current.state is not JobState.RUNNING:
                        self._finish(job_id, fence, JobState.SUCCEEDED)
                        return
                    artifact_id = staged.artifact.artifact_id
                    try:
                        self.registry.get(artifact_id)
                    except LabError as exc:
                        if exc.info.code != "NOT_FOUND":
                            raise
                        self.registry.register(staged.artifact)
                        registered = True
                    else:
                        registered = False
                    try:
                        self.store.transition(job_id, fence, JobState.SUCCEEDED, result_ref=artifact_id)
                        adopted = registered
                    finally:
                        if registered and not adopted:
                            self.registry.unregister(artifact_id)
            finally:
                if not adopted:
                    staged.discard()
        except StaleFenceError:
            return
        except LabError as e:
            self._finish(job_id, fence, JobState.FAILED, redact_info(e.info))
        except Exception as exc:
            log.error("Install job failed with an unexpected error.")
            self._finish(job_id, fence, JobState.FAILED, unexpected_end(exc))

    def _finish(self, job_id: str, fence: int, state: JobState, error: ErrorInfo | None = None) -> JobReceipt:
        try:
            current = self.store.get(job_id)
            while current.fence == fence and current.state in (JobState.RUNNING, JobState.CANCEL_REQUESTED):
                cancelling = current.state is JobState.CANCEL_REQUESTED
                try:
                    return self.store.transition(job_id, fence, JobState.CANCELLED if cancelling else state,
                                                 error=None if cancelling else error)
                except LabError:
                    latest = self.store.get(job_id)
                    if latest.fence == current.fence and latest.state is current.state:
                        raise
                    current = latest
            return current
        except Exception as exc:
            raise UnwrittenEnd(fence, state, error) from exc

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
        with self._lock:
            loaded = self._loaded[0] if self._loaded else None
            return [ModelEntry(artifact=a, loaded=bool(loaded and loaded.artifact_id == a.artifact_id),
                               profile_id=loaded.profile_id if loaded and loaded.artifact_id == a.artifact_id else None)
                    for a in self.registry.list()]

    def default_profile(self, artifact_id: str) -> ModelProfile:
        with self._lock:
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
        with self._lock:
            profile = self.default_profile(artifact_id)
            self.load(profile)
            return profile

    @_guard
    def load(self, profile: ModelProfile) -> LoadedModel:
        with self._lock:
            if self._active_chat:
                raise _err("BUSY", "load", "A generation is running.", "Stop it first.")
            artifact = self.registry.get(profile.artifact_id)
            self._validate_entry_file(profile, artifact)
            engine = self.engines.get(profile.engine)
            if engine is None or engine.version() is None:
                raise _err("ENGINE_MISSING", "load", f"Engine {profile.engine} is not installed.",
                           f"Install {profile.engine}, then run doctor. {_REPAIR_HINT}")
            if self._loaded:
                if self._loaded[0] == profile and not self._unload_failed:
                    return self._loaded[1]
                self._unload_locked()
            model = engine.load(profile, artifact)
            self._loaded = (profile, model)
            return model

    def _validate_entry_file(self, profile: ModelProfile, artifact: InstalledArtifact) -> None:
        try:
            data_root = self.data_root.resolve()
            local_dir = Path(artifact.local_dir)
            artifact_root = local_dir.resolve()
            if not local_dir.is_absolute() or artifact_root == data_root or not artifact_root.is_relative_to(data_root):
                raise ValueError("Invalid artifact root")
            entry = profile.entry_file
            if entry is None and profile.engine != "llama.cpp":
                return
            if entry is None or ":" in entry or entry not in {f.path for f in artifact.files}:
                raise ValueError("Invalid entry file")
            resolved = (artifact_root / check_relative_path(entry)).resolve()
            if resolved == artifact_root or not resolved.is_relative_to(artifact_root):
                raise ValueError("Invalid entry file")
        except (OSError, RuntimeError, ValueError):
            raise _err("UNSAFE_PATH", "load", "The entry file must belong to the registered artifact.") from None

    def _unload_locked(self) -> None:
        if self._loaded:
            profile, model = self._loaded
            eng = self.engines.get(profile.engine)
            if eng:
                try:
                    eng.unload(model)
                except Exception:
                    if self._unload_failed:
                        # second failure in a row: stop tracking the model so the next load is not blocked
                        self._loaded = None
                        self._unload_failed = False
                    else:
                        # first failure: keep reporting the model as loaded; a retry reaches the engine again
                        self._unload_failed = True
                    raise
            self._loaded = None
            self._unload_failed = False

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
        if not messages:
            raise _err("BAD_REQUEST", "generate", "At least one message is required.")
        if idempotency_key is not None and len(idempotency_key) > 128:
            raise _err("BAD_REQUEST", "generate", "A bounded idempotency key is required.")
        key = idempotency_key or uuid.uuid4().hex
        digest = canonical_digest([message.model_dump(mode="json") for message in messages])
        explicit_params = params.model_dump(mode="json") if params is not None else None
        with self._lock:
            existing = self.store.find_by_key(key)
            if existing is not None:
                request = self.store.request(existing.job_id)
                if (existing.kind is not JobKind.GENERATE or request.get("messages_sha256") != digest
                        or (profile_id is not None and request.get("profile_id") != profile_id)
                        or (explicit_params is not None and request.get("params") != explicit_params)):
                    raise _err("CONFLICT", "generate", "Idempotency key reused with a different request.",
                               "Use a new idempotency key.")
                if (existing.state in _UNCLAIMED and not self._active_chat and self._loaded
                        and self._loaded[0].profile_id == request["profile_id"]):
                    profile, model = self._loaded
                    self._start_chat_worker(existing, profile, model, messages,
                                            SamplingParams.model_validate(request["params"]))
                return existing
            if self._active_chat:
                raise _err("BUSY", "generate", "Another generation is running.", "Wait or stop it first.", True)
            if not self._loaded or (profile_id and self._loaded[0].profile_id != profile_id):
                raise _err("MISSING_ARTIFACT", "generate", "That model is not loaded.", "Select and load a model first.")
            profile, model = self._loaded
            sampling = params or profile.params
            receipt = self.store.submit(  # prompts stay in memory; only a digest is durable
                JobKind.GENERATE, key,
                {"profile_id": profile.profile_id, "messages_sha256": digest, "params": sampling.model_dump(mode="json")},
                ResourceRequest(gpu_exclusive=True))
            if receipt.state in _UNCLAIMED:
                self._start_chat_worker(receipt, profile, model, messages, sampling)
            return receipt

    def _start_chat_worker(self, receipt: JobReceipt, profile: ModelProfile, model: LoadedModel,
                           messages: list[ChatMessage], params: SamplingParams) -> None:
        job_id = receipt.job_id
        log_ = _ChatLog()
        thread = threading.Thread(target=self._run_chat, args=(job_id, profile, model, list(messages), params, log_),
                                  daemon=True, name=f"chat-{job_id}")
        thread.start()
        self._logs[job_id] = log_
        self._threads[job_id] = thread
        self._active_chat = job_id
        for old in [job for job, events in self._logs.items() if events.finished][:-_MAX_LOGS]:
            del self._logs[old]

    @staticmethod
    def _chat_terminal_event(receipt: JobReceipt, seq: int) -> GenerateEvent:
        if receipt.state is JobState.SUCCEEDED:
            return GenerateEvent(seq=seq, type="done")
        error = receipt.error
        if receipt.state is JobState.CANCELLED:
            error = ErrorInfo(code="CANCELLED", stage="generate", retryable=False, message="Generation stopped.")
        return GenerateEvent(seq=seq, type="error", error=redact_info(error) if error else ErrorInfo(
            code="INTERRUPTED", stage="generate", retryable=True, message="Generation was interrupted."))

    def _run_chat(self, job_id, profile, model, messages, params, log_: _ChatLog) -> None:
        seq = 0
        redactor = StreamRedactor()
        terminal_event = None

        def emit(ev: GenerateEvent) -> None:
            nonlocal seq
            log_.add(ev.model_copy(update={"seq": seq}))
            seq += 1

        try:
            try:
                fence = self.store.claim(job_id).fence
            except LabError:
                receipt = self.store.get(job_id)
                if receipt.state.terminal or receipt.state is JobState.INTERRUPTED:
                    terminal_event = self._chat_terminal_event(receipt, seq)
                return
            cancel = _StoreCancel(self.store, job_id, fence)
            error: ErrorInfo | None = None
            usage: list[GenerateEvent] = []
            try:
                engine = self.engines.get(profile.engine)
                if engine is None:
                    raise _err("ENGINE_MISSING", "generate", "The loaded model's engine is unavailable.")
                for ev in engine.generate(model, messages, params, cancel):
                    if ev.type == "delta":
                        text = redactor.feed(ev.text)
                        if text:
                            emit(GenerateEvent(seq=0, type="delta", text=text))
                    elif ev.type == "usage":
                        usage.append(GenerateEvent(seq=0, type="usage", usage=redact_json(ev.usage)))
                    else:
                        if ev.type == "error":
                            error = redact_info(ev.error) if ev.error else ErrorInfo(
                                code="INTERNAL", stage="generate", retryable=False, message="Generation failed.")
                        break
            except LabError as exc:
                error = redact_info(exc.info)
            except Exception:
                log.error("Chat job failed with an unexpected error.")
                error = ErrorInfo(code="INTERNAL", stage="generate", retryable=False,
                                  message="Unexpected internal error.")
            final = self._finish(job_id, fence, JobState.FAILED if error else JobState.SUCCEEDED, error)
            remainder = redactor.finish()
            if remainder:
                emit(GenerateEvent(seq=0, type="delta", text=remainder))
            for ev in usage:
                emit(ev)
            terminal_event = self._chat_terminal_event(final, seq)
        finally:
            with self._lock:
                if self._active_chat == job_id:
                    self._active_chat = None
                if terminal_event is not None:
                    emit(terminal_event)
                log_.finish()

    def chat_events(self, job_id: str, after: int = -1, timeout: float = 120.0) -> Iterator[GenerateEvent]:
        with self._lock:
            log_ = self._logs.get(job_id)
        if log_ is None:
            receipt = self.store.get(job_id)
            if receipt.kind is not JobKind.GENERATE or not (receipt.state.terminal or receipt.state is JobState.INTERRUPTED):
                raise _err("NOT_FOUND", "generate", "Unknown or expired chat job.")
            yield self._chat_terminal_event(receipt, max(0, after + 1))
            return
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
