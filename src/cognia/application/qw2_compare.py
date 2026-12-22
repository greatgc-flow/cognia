"""Compose the offline synthetic comparison and its durable parent ledger."""

import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from pathlib import Path
from threading import Event, Lock, Thread
from uuid import uuid4

from cognia.application import reports
from cognia.application.compare_live import CompareLive, LocalPreviewCache
from cognia.contracts.lab import (
    CaseResult, ChatMessage, ErrorInfo, InstalledArtifact, JobKind,
    JobState, LabError, LoadedModel, ModelProfile, PinnedRepo, PlannedFile,
    ResourceRequest, RunSpec, SampleManifest, SamplingParams, canonical_digest,
)
from cognia.lab.datasets.sample import build_sample
from cognia.lab.engines._common import local_host
from cognia.lab.experiments import smoke
from cognia.lab.experiments.manifest import manifest_bytes
from cognia.lab.experiments.runner import ExperimentRunner
from cognia.lab.experiments.score import _fts_ranking, score
from cognia.lab.experiments.spec import freeze_run

ARMS = ("lexical", "e5-small", "e5-large", "llm-extract")
EXTRACTION_TEMPLATE = (
    "/no_think\nExtract one named entity or identifier from the passage. "
    "Reply with its text only.\n{source_text}"
)
_DATASET = "datasets/synthetic_cks/examples.jsonl"
_SOURCE_SHA = "b2e88559584482c78c8a8c7cef76b25d8d4f54f5ec54b2ede139096097c7383c"
_REVISION = "2856f0919d7c72dee6768c7da214525921ab59ce"
_LICENSE = "original, authored for this project"
_SAMPLING = SamplingParams(temperature=0, seed=7, max_tokens=32)
_EXTRACTION_CONTEXT_TOKENS = 4096
_EXTRACTION_CONTROL_MARKER = re.compile(r"</?think>|<\|(?:im_start|im_end|endoftext)\|>")
# The frozen four-arm manifest holds 80 case IDs and their associated pins.
_MAX_REPLAY_BYTES = 1024 * 1024
_LIMITS = {"budget_seconds": 300, "max_output_tokens": 32}
_DISPATCH_CANCELLED = ErrorInfo(
    code="CANCELLED", stage="comparison", message="Comparison dispatch was cancelled.", retryable=False,
)
_GATE = Lock()
_MAX_WORKERS_PER_ROOT = 1
_ACTIVE_WORKER_ROOTS: dict[str, int] = {}
_ACTIVE_CHILDREN: dict[tuple[Path, str], ExperimentRunner] = {}
_APPROVED = {
    "e5-small": ("intfloat/multilingual-e5-small", "transformers", "mean", "384", "cpu"),
    "e5-large": ("intfloat/multilingual-e5-large", "transformers", "mean", "1024", "cpu"),
    "llm-extract": ("unsloth/Qwen3-1.7B-GGUF", "llama.cpp", "none", "none", "cuda:0+cpu"),
}


def _error(code, message):
    return LabError(ErrorInfo(code=code, stage="comparison", message=message, retryable=False))


def _bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _dataset():
    package = files("cognia.application").joinpath("qw2_data")
    try:
        data = package.joinpath("examples.jsonl").read_bytes()
        manifest = json.loads(package.joinpath("MANIFEST.json").read_bytes())
        if (
            sha256(data).hexdigest() != _SOURCE_SHA
            or manifest != {
                "source_path": "tests/fixtures/synthetic_cks/examples.jsonl", "source_sha256": _SOURCE_SHA,
                "count": 20, "license": _LICENSE, "revision": _REVISION,
            }
        ):
            raise ValueError
        rows = [json.loads(line) for line in data.splitlines()]
        if len(rows) != 20:
            raise ValueError
    except (ValueError, OSError):
        raise _error("INTEGRITY_FAILED", "The packaged synthetic sample differs from its pin.") from None
    repo = PinnedRepo(kind="dataset", repo_id="cognia/synthetic-cks", commit=_REVISION)
    sample = build_sample(
        repo, "synthetic", "test", 7, [("examples.jsonl", rows)], {"text": "source_text"},
        n=20, id_column="id", stratify_by="language",
    )
    texts = {f"id:{row['id']}": row["source_text"] for row in rows}
    return data, rows, sample, {key: texts[key] for key in sample.row_ids}


def _inventory(records):
    return canonical_digest([
        {"path": item.path, "size": item.size, "sha256": item.sha256}
        for item in sorted(records, key=lambda item: item.path)
    ])


def _read_replay(path):
    try:
        with path.open("rb") as manifest:
            raw = manifest.read(_MAX_REPLAY_BYTES + 1)
    except FileNotFoundError:
        raise _error("NOT_FOUND", "The comparison manifest was not found.") from None
    except OSError:
        raise _error("BAD_REQUEST", "The comparison manifest could not be read.") from None
    return _validate_replay(raw)


def _validate_replay(raw: bytes) -> bytes:
    if not isinstance(raw, bytes):
        raise _error("BAD_REQUEST", "Replay requires comparison manifest bytes.")
    if len(raw) > _MAX_REPLAY_BYTES:
        raise _error("BAD_REQUEST", "The comparison manifest exceeds the size limit.")
    try:
        value = json.loads(raw)
        if (
            type(value) is not dict or value.keys() != {"version", "complete", "dataset", "sample", "children"}
            or type(value["version"]) is not int or value["version"] != 1 or value["complete"] is not True
            or type(value["dataset"]) is not dict or value["dataset"].keys() != {"sha256", "license", "revision"}
            or any(type(item) is not str for item in value["dataset"].values())
            or type(value["children"]) is not list
            or len(value["children"]) != len(ARMS) or _bytes(value) != raw
        ):
            raise ValueError
        SampleManifest.model_validate(value["sample"])
        for arm, child in zip(ARMS, value["children"], strict=True):
            if (
                type(child) is not dict or child.keys() != {"arm_id", "manifest", "pins"}
                or child["arm_id"] != arm or type(child["pins"]) is not dict
                or any(type(pin) is not str for pin in child["pins"].values())
            ):
                raise ValueError
            manifest_bytes(child["manifest"])
    except (ValueError, TypeError, RecursionError, LabError):
        raise _error("BAD_REQUEST", "A replay needs a complete canonical comparison manifest.") from None
    return raw


class _Lexical:
    engine_id = "none"

    def load(self, profile, artifact):
        return LoadedModel(handle=artifact.artifact_id, profile_id=profile.profile_id, engine="none", device="cpu")

    def unload(self, model):
        pass


@dataclass(frozen=True)
class _Arm:
    profile: ModelProfile
    artifact: InstalledArtifact
    spec: RunSpec
    pins: dict[str, str]
    manifest: dict


def _evaluate(arm, pool):
    profile = arm.profile.profile_id
    vectors = {}

    def evaluate(engine, model, case_id, cancel):
        text = pool[case_id]
        if profile == "llm-extract":
            messages = [ChatMessage(role="user", content=EXTRACTION_TEMPLATE.format(source_text=text))]
            events = list(engine.generate(model, messages, _SAMPLING, cancel))
            output = "".join(event.text for event in events if event.type == "delta").strip()
            if (
                not any(character.isalpha() or character.isdigit() for character in output)
                or _EXTRACTION_CONTROL_MARKER.search(output) is not None
                or not output.isprintable()
                or [e.type for e in events].count("done") != 1
                or events[-1].type != "done"
            ):
                raise _error("BAD_REQUEST", "The extraction generation was incomplete or unusable.")
            result = {"extraction": output}
            reason = events[-1].finish_reason
            if reason is not None:
                result["finish_reason"] = reason
            if reason == "length":
                return (CaseResult(case_id=case_id, status="FAIL",
                                   reason="TRUNCATED: output stopped at the token limit"), _bytes(result))
        else:
            query = re.search(r"[^\W_]+", text).group()
            if profile == "lexical":
                result = {"exact": sorted(key for key, value in pool.items() if query in value), "fts5": _fts_ranking(pool, query)}
            else:
                prefix = json.loads(arm.pins["prefix"]) if arm.pins["prefix"] else {}
                dimensions = int(arm.pins["dimensions"])
                if not vectors:
                    passages = engine.embed(model, [prefix.get("passage", "") + value for value in pool.values()])
                    if len(passages) != len(pool) or any(len(vector) != dimensions for vector in passages):
                        raise _error("INTEGRITY_FAILED", "The passage embedding shape differs from its pin.")
                    vectors.update(zip(pool, passages, strict=True))
                queries = engine.embed(model, [prefix.get("query", "") + query])
                if len(queries) != 1 or len(queries[0]) != dimensions:
                    raise _error("INTEGRITY_FAILED", "The query embedding shape differs from its pin.")
                ranked = score(pool, query, vectors, queries[0], {}, expected_ids=pool.keys(), slots={})
                result = {"cosine": ranked["cosine"]}
        return CaseResult(case_id=case_id, status="PASS"), _bytes(result)

    return evaluate


class _LinkedRunner(ExperimentRunner):
    _UNLINKED_CANCEL_ATTEMPTS = 2

    def __init__(self, comparison, parent, index):
        super().__init__(comparison.jobs, comparison.evidence_root)
        self.comparison = comparison
        self.parent = parent
        self.index = index

    def _cancel_unlinked(self, job_id):
        # Recheck for a terminal winner before retrying. If storage stays
        # unavailable, the caller reports only the link failure.
        for _ in range(self._UNLINKED_CANCEL_ATTEMPTS):
            try:
                if self.comparison.jobs.get(job_id).state.terminal:
                    return
                self.cancel(job_id)
                return
            except (LabError, OSError):
                continue

    def run(self, job_id, spec, pins, profiles, *, evaluate):
        comparison = self.comparison
        key = (comparison.store.root, job_id)
        with _GATE:
            try:
                ledger = comparison._read(self.parent)
                ledger["arms"][self.index]["job_id"] = job_id
                comparison._write(self.parent, ledger)
            except (OSError, LabError):
                self._cancel_unlinked(job_id)
                raise _error("INTERNAL", "The comparison child could not be linked.") from None
            if comparison._cancelled(self.parent):
                return self.cancel(job_id)
            _ACTIVE_CHILDREN[key] = self
        try:
            return super().run(job_id, spec, pins, profiles, evaluate=evaluate)
        except LabError:
            receipt = comparison.jobs.get(job_id)
            if receipt.state == JobState.CANCELLED:
                return receipt
            raise
        finally:
            with _GATE:
                _ACTIVE_CHILDREN.pop(key, None)


class OfflineComparison:
    def __init__(self, jobs, registry, runner, store, *, read_arm_pins=None, resolve_arm_engine=None, probe=None):
        self.jobs = jobs
        self.registry = registry
        self.runner = runner
        self.store = store
        self.evidence_root = store.child(store.root, "evidence")
        self.ledger_root = store.child(self.evidence_root, "qw2")
        self._read_pins = read_arm_pins
        self._resolve_engine = resolve_arm_engine
        self._probe = probe

    def _path(self, job_id):
        if not re.fullmatch(r"[0-9A-Za-z_-]{1,100}", job_id):
            raise _error("NOT_FOUND", "The comparison job was not found.")
        return self.store.child(self.ledger_root, f"{job_id}.json")

    def _read(self, job_id):
        try:
            return json.loads(self._path(job_id).read_bytes())
        except FileNotFoundError:
            raise _error("NOT_FOUND", "The comparison job was not found.") from None
        except (OSError, ValueError):
            raise _error("INTEGRITY_FAILED", "The comparison ledger could not be read.") from None

    def _write(self, job_id, ledger):
        path = self._path(job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.store.child(path.parent, f".{uuid4().hex}.pending")
        try:
            with temp.open("xb") as output:
                output.write(_bytes(ledger))
                output.flush()
                os.fsync(output.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

    def _stage(self, data):
        path = self.store.child(self.store.root, _DATASET)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            temp = self.store.child(path.parent, f".{uuid4().hex}.pending")
            try:
                with temp.open("xb") as output:
                    output.write(data)
                    output.flush()
                    os.fsync(output.fileno())
                try:
                    os.link(temp, path)
                except FileExistsError:
                    pass
            finally:
                temp.unlink(missing_ok=True)
        smoke._verify_file(self.store.root, _DATASET, _SOURCE_SHA, size=len(data))
        return path

    def _model(self, arm):
        from cognia.application import wiring

        reader = self._read_pins or getattr(wiring, "read_arm_pins", None)
        if reader is None:
            raise _error("UNPINNED", "The model has no approved local pins.")
        pin = reader(self.store.root, arm)
        repo, engine, pooling, dimensions, device = _APPROVED[arm]
        extract = arm == "llm-extract"
        prefix = "" if extract else '{"passage":"passage: ","query":"query: "}'
        expected = {
            "profile_id": arm, "repo_id": repo, "engine": engine, "pooling": pooling, "dimensions": dimensions,
            "device": device, "task": "chat" if extract else "embedding", "prefix": prefix,
            "runtime": wiring.runtime_label(not extract),
            "normalize": "none" if extract else "true", "quantization": "Q4_K_M" if extract else "",
        }
        keys = expected.keys() | {"artifact_id", "entry_file", "license", "revision", "asset_sha256", "tokenizer"}
        if pin.keys() != keys or any(type(value) is not str for value in pin.values()):
            raise _error("UNPINNED", "The model companion pin is incomplete.")
        if any(pin[key] != value for key, value in expected.items()):
            code = "UNSUPPORTED" if any(pin[key] != expected[key] for key in ("pooling", "runtime")) else "INTEGRITY_FAILED"
            raise _error(code, "The model pin differs from the approved arm.")
        smoke._verify_license(pin, "license")
        try:
            artifact = self.registry.get(pin["artifact_id"])
        except LabError as exc:
            if exc.info.code == "NOT_FOUND":
                raise _error("MISSING_ARTIFACT", "The pinned artifact is absent from the registry.") from None
            raise
        if not artifact.pinned:
            raise _error("UNPINNED", "The model artifact is unpinned.")
        if (
            artifact.repo.kind != "model" or artifact.repo.repo_id != repo or artifact.repo.commit != pin["revision"]
            or _inventory(artifact.files) != pin["asset_sha256"]
            or not artifact.files or len({item.path for item in artifact.files}) != len(artifact.files)
        ):
            raise _error("INTEGRITY_FAILED", "The model registration differs from its approved pin.")
        view = Path(artifact.local_dir)
        try:
            checked = self.store.checked(view).resolve(strict=True)
            managed_view = checked.parent == self.store.root / "artifacts" and checked.is_dir()
        except (LabError, OSError, ValueError):
            managed_view = False
        if not managed_view:
            raise _error("INTEGRITY_FAILED", "The model registration does not point to a managed artifact directory.")
        entry = pin["entry_file"]
        tokenizer = [item for item in artifact.files if item.role == "tokenizer"]
        if extract:
            model_files = {item.path for item in artifact.files if item.role == "weights"}
            tokenizer_valid = (
                re.fullmatch(r"Qwen3-1\.7B-Q4_K_M(?:-00001-of-\d{5})?\.gguf", entry) is not None
                and entry in model_files and pin["tokenizer"] == pin["asset_sha256"]
            )
        else:
            tokenizer_valid = not entry and bool(tokenizer) and _inventory(tokenizer) == pin["tokenizer"]
        if not tokenizer_valid:
            raise _error("INTEGRITY_FAILED", "The model entry or tokenizer differs from its approved pin.")
        return ModelProfile(
            profile_id=arm, artifact_id=artifact.artifact_id, engine=engine, task=pin["task"],
            entry_file=entry or None, quantization=pin["quantization"] or None,
            gpu_layers=-1 if extract else None, params=_SAMPLING,
            **({"context_tokens": _EXTRACTION_CONTEXT_TOKENS} if extract else {}),
        ), artifact, pin

    def _arm(self, arm, path, sample, parent):
        if arm == "lexical":
            profile = ModelProfile(profile_id=arm, artifact_id="qw2-c1", engine="none")
            artifact = InstalledArtifact(
                artifact_id=profile.artifact_id, plan_digest=_SOURCE_SHA, repo=sample.repo,
                files=(PlannedFile(path=path.name, size=path.stat().st_size, sha256=_SOURCE_SHA,
                                   digest_source="local", role="data"),),
                local_dir=str(path.parent), pinned=True, verified="local", installed_at="2026-12-17T00:00:00Z",
            )
            pin = {"revision": _REVISION, "tokenizer": "none", "pooling": "none", "prefix": "", "device": "cpu"}
        else:
            profile, artifact, pin = self._model(arm)
        asset = {"profile_id": arm, "asset_sha256": _inventory(artifact.files), "revision": artifact.repo.commit}
        root = Path(artifact.local_dir)
        for item in artifact.files:
            self._check_preparing(parent)
            checked = self.store.child(root, item.path)
            smoke._verify_file(
                self.store.root, checked.relative_to(self.store.root).as_posix(), item.sha256 or "",
                size=item.size, check_cancelled=lambda: self._check_preparing(parent),
            )
        extract = arm == "llm-extract"
        spec = RunSpec(
            task="extraction" if extract else "retrieval", profiles=(arm,), dataset=sample, seed=7,
            prompt_version="qw2-extract-v1" if extract else "qw2-retrieval-v1", evaluator="qw2-synthetic-smoke-v1",
            network_policy="offline", **_LIMITS,
        )
        pins = {
            **pin, "dataset_path": _DATASET, "dataset_license": _LICENSE, "dataset_sha256": _SOURCE_SHA,
            "dataset_revision": _REVISION, "evaluator": spec.evaluator, "chunk": "whole-source", "code": "qw2-v1",
            "prompt": sha256(EXTRACTION_TEMPLATE.encode("utf-8")).hexdigest() if extract else spec.prompt_version,
            "limits": _bytes(_LIMITS).decode(), "model_identity": _bytes(profile.model_dump(mode="json")).decode(),
        }
        if extract:
            pins["context_tokens"] = str(profile.context_tokens)
        if arm != "lexical":
            for field in ("license", "revision", "asset_sha256"):
                pins[f"profile.{arm}.{field}"] = pin[field]
        spec_digest, pins_digest, cases = freeze_run(spec, pins, sample.row_ids)
        manifest = {
            "manifest_version": 1, "spec_digest": spec_digest, "pins_digest": pins_digest, "cases": list(cases),
            "dataset": {"id": sample.repo.repo_id, "config": sample.config, "split": sample.split,
                        "sample_digest": sample.sample_digest},
            "profiles": [asset], "evaluator": spec.evaluator, "device": pins["device"], "limits": _LIMITS,
        }
        return _Arm(profile, artifact, spec, pins, manifest)

    def _check_preparing(self, parent):
        if parent is not None and self._cancelled(parent):
            raise LabError(_DISPATCH_CANCELLED)

    def _prepare(self, supplied, parent=None):
        self._check_preparing(parent)
        data, _, sample, pool = _dataset()
        path = self._stage(data)
        arms = []
        children = []
        for arm in ARMS:
            self._check_preparing(parent)
            try:
                prepared = self._arm(arm, path, sample, parent)
            except LabError as exc:
                if arm == "lexical" or exc.info.code == "CANCELLED":
                    raise
                arms.append(exc.info)
                children.append({"arm_id": arm, "unavailable": exc.info.code})
            else:
                arms.append(prepared)
                children.append({"arm_id": arm, "manifest": prepared.manifest, "pins": prepared.pins})
        identity = {
            "version": 1, "complete": all(isinstance(arm, _Arm) for arm in arms),
            "dataset": {"sha256": _SOURCE_SHA, "license": _LICENSE, "revision": _REVISION},
            "sample": sample.model_dump(mode="json"), "children": children,
        }
        if supplied is not None and _bytes(identity) != supplied:
            raise _error("INTEGRITY_FAILED", "The comparison manifest differs from the approved pins.")
        return identity, arms, pool

    def _submit(self, sample, identity=None):
        receipt = self.jobs.submit(
            JobKind.EXPERIMENT, f"qw2:{uuid4().hex}", {"qw2": sample}, ResourceRequest(),
        )
        try:
            self._write(receipt.job_id, {
                "identity": identity,
                "arms": [{"arm_id": arm, "job_id": None, "error": None} for arm in ARMS],
            })
        except (LabError, OSError):
            error = _error("INTERNAL", "The comparison ledger could not be initialized.")
            self._finish_failure(receipt.job_id, error, ledger_created=False)
            raise error from None
        return receipt

    def _cancelled(self, parent):
        return self.jobs.get(parent).state in (JobState.CANCELLED, JobState.CANCEL_REQUESTED)

    def _execute_arm(self, parent, index, arm, pool):
        from cognia.application import wiring

        resources = ResourceRequest()
        if arm.profile.engine == "none":
            engine = _Lexical()
        else:
            factory = self._resolve_engine or getattr(wiring, "resolve_arm_engine", None)
            if factory is None:
                raise _error("ENGINE_MISSING", "The approved model engine is unavailable.")
            engine = factory(arm.profile, arm.artifact, data_root=self.store.root, device=arm.pins["device"])
            host = self._probe() if self._probe and arm.pins["device"] != "cpu" else local_host(self.store.root)
            resources = engine.estimate(list(arm.artifact.files), arm.profile, host)
        receipt, manifest = smoke.run_smoke(
            self.jobs, _LinkedRunner(self, parent, index), arm.spec, arm.pins,
            [(engine, arm.profile, arm.artifact)], evaluate=_evaluate(arm, pool),
            idempotency_key=f"qw2:{parent}:{arm.profile.profile_id}", resources=resources, data_root=self.store.root,
            check_cancelled=lambda: self._check_preparing(parent),
        )
        if manifest != arm.manifest:
            raise _error("INTEGRITY_FAILED", "The child manifest differs from the frozen companion.")
        if receipt.state != JobState.SUCCEEDED:
            return receipt.error or _error("CANCELLED", "The child was cancelled.").info
        return None

    def _run(self, parent, arms, pool):
        with _GATE:
            if self._cancelled(parent):
                return
            claim = self.jobs.claim(parent)
        for index, arm in enumerate(arms):
            try:
                if self._cancelled(parent):
                    error = _DISPATCH_CANCELLED
                elif isinstance(arm, ErrorInfo):
                    error = arm
                else:
                    error = self._execute_arm(parent, index, arm, pool)
            except LabError as exc:
                error = exc.info
            except MemoryError:
                error = _error("INSUFFICIENT_MEMORY", "The model exceeded available memory.").info
            except Exception:
                error = _error("INTERNAL", "The arm could not be evaluated.").info
            with _GATE:
                ledger = self._read(parent)
                ledger["arms"][index]["error"] = error.model_dump(mode="json") if error else None
                self._write(parent, ledger)
                self.jobs.update(parent, claim.fence, stage=f"arm-{index + 1}-of-{len(ARMS)}")
        with _GATE:
            state = JobState.CANCELLED if self._cancelled(parent) else JobState.SUCCEEDED
            self.jobs.transition(
                parent, claim.fence, state, result_ref=self._path(parent).relative_to(self.evidence_root).as_posix(),
            )

    def run_cli(self, source, target):
        supplied = _read_replay(source) if source is not None else None
        with self.store.job_lock("qw2-comparison"):
            identity, arms, pool = self._prepare(supplied)
            parent = self._submit(identity["sample"], identity)
            try:
                self._run(parent.job_id, arms, pool)
            except (LabError, OSError) as exc:
                self._finish_failure(parent.job_id, exc)
                raise
        result = self.status(parent.job_id)
        if target is not None and not result["partial"]:
            from cognia.application.lab_compare import _write_manifest

            _write_manifest(target, _bytes(identity))
        return result

    def _finish_failure(self, parent, exc, *, ledger_created=True):
        info = exc.info if isinstance(exc, LabError) else _error("INTERNAL", "The comparison ledger is unavailable.").info
        with _GATE:
            job = self.jobs.get(parent)
            if job.state in (JobState.PLANNED, JobState.QUEUED):
                job = self.jobs.claim(parent)
            if job.state in (JobState.RUNNING, JobState.CANCEL_REQUESTED):
                state = JobState.CANCELLED if job.state == JobState.CANCEL_REQUESTED else JobState.FAILED
                result_ref = (
                    self._path(parent).relative_to(self.evidence_root).as_posix() if ledger_created else None
                )
                self.jobs.transition(parent, job.fence, state, error=info, result_ref=result_ref)

    def _background(self, parent):
        self._run_background(parent, None)

    def _run_background(self, parent, supplied):
        try:
            with self.store.job_lock("qw2-comparison"):
                identity, arms, pool = self._prepare(supplied, parent)
                with _GATE:
                    if self._cancelled(parent):
                        return
                    ledger = self._read(parent)
                    ledger["identity"] = identity
                    self._write(parent, ledger)
                self._run(parent, arms, pool)
        except (LabError, OSError) as exc:
            self._finish_failure(parent, exc)
        except Exception as exc:
            self._finish_failure(parent, exc)

    def start(self, spec):
        request = RunSpec.model_validate(spec)
        _, _, sample, _ = _dataset()
        mapping = request.dataset.field_map
        normalized = request.dataset.model_copy(update={"field_map": sample.field_map})
        if (
            mapping not in (sample.field_map, {"query": "source_text"}) or normalized != sample
            or request.profiles != ARMS or request.task != "retrieval" or request.seed != 7
            or request.max_output_tokens != _LIMITS["max_output_tokens"]
            or request.budget_seconds not in (None, _LIMITS["budget_seconds"])
            or request.prompt_version != "retrieval-v1" or request.evaluator != "recall"
            or request.comparison_axis is not None
        ):
            raise _error("BAD_REQUEST", "The request differs from the frozen comparison sample or settings.")
        return self._dispatch(sample)

    def replay_manifest(self, raw: bytes) -> dict:
        supplied = _validate_replay(raw)
        _, _, sample, _ = _dataset()
        return self._dispatch(sample, supplied)

    def download_manifest(self, job_id: str) -> bytes:
        result = self.status(job_id)
        if result["state"] != JobState.SUCCEEDED.value or result["partial"]:
            raise _error("CONFLICT", "A complete successful comparison is required.")
        return _validate_replay(_bytes(self._read(job_id)["identity"]))

    def _dispatch(self, sample, supplied=None):
        root = os.path.normcase(str(self.store.root.resolve()))
        with _GATE:
            admitted = _ACTIVE_WORKER_ROOTS.get(root, 0) < _MAX_WORKERS_PER_ROOT
            if admitted:
                _ACTIVE_WORKER_ROOTS[root] = _ACTIVE_WORKER_ROOTS.get(root, 0) + 1

        busy = LabError(ErrorInfo(
            code="BUSY", stage="comparison", message="A comparison worker is already active for this data root.",
            retryable=True,
        ))

        def release():
            with _GATE:
                if _ACTIVE_WORKER_ROOTS.get(root, 0) <= 1:
                    del _ACTIVE_WORKER_ROOTS[root]
                else:
                    _ACTIVE_WORKER_ROOTS[root] -= 1

        def run_worker(parent_id):
            worker_started.set()
            try:
                if supplied is None:
                    self._background(parent_id)
                else:
                    self._run_background(parent_id, supplied)
            finally:
                release()

        worker_started = Event()
        start_succeeded = False
        try:
            parent = self._submit(sample.model_dump(mode="json"))
            if not admitted:
                self._finish_failure(parent.job_id, busy)
                parent = self.jobs.get(parent.job_id)
                return {**parent.model_dump(mode="json"), "arm_ids": list(ARMS)}
            try:
                worker = Thread(target=run_worker, args=(parent.job_id,), daemon=True)
                worker.start()
                start_succeeded = True
            except (RuntimeError, OSError, MemoryError):
                self._finish_failure(parent.job_id, _error("INTERNAL", "Comparison worker dispatch failed."))
                parent = self.jobs.get(parent.job_id)
        finally:
            if admitted and not start_succeeded and not worker_started.is_set():
                release()
        return {**parent.model_dump(mode="json"), "arm_ids": list(ARMS)}

    def owns_job(self, job_id: str) -> bool:
        return "qw2" in self.jobs.request(job_id) or self._is_linked_child(job_id)

    def _is_linked_child(self, job_id: str) -> bool:
        key = self.jobs.get(job_id).idempotency_key.split(":")
        if len(key) != 3 or key[0] != "qw2" or key[2] not in ARMS:
            return False
        try:
            ledger = self._read(key[1])
        except LabError as exc:
            if exc.info.code == "NOT_FOUND":
                return False
            raise
        return any(slot["job_id"] == job_id for slot in ledger["arms"])

    def cancel(self, job_id):
        with _GATE:
            request = self.jobs.request(job_id)
            if "qw2" not in request:
                if not self._is_linked_child(job_id):
                    raise _error("NOT_FOUND", "The comparison arm was not found.")
                return self._cancel_child(job_id).model_dump(mode="json")
            job = self.jobs.get(job_id)
            if job.state.terminal or job.state is JobState.INTERRUPTED:
                return job.model_dump(mode="json")
            ledger = self._read(job_id)
            if job.state in (JobState.PLANNED, JobState.QUEUED):
                error = _DISPATCH_CANCELLED.model_dump(mode="json")
                for slot in ledger["arms"]:
                    slot["error"] = error
                self._write(job_id, ledger)
            job = self.runner.cancel(job_id)
            for slot in ledger["arms"]:
                child = slot["job_id"]
                if child and self.jobs.get(child).state in (
                    JobState.PLANNED, JobState.QUEUED, JobState.RUNNING, JobState.CANCEL_REQUESTED,
                ):
                    try:
                        self._cancel_child(child)
                    except LabError as exc:
                        if exc.info.code != "INVALID_TRANSITION":
                            raise
        return job.model_dump(mode="json")

    def _cancel_child(self, job_id):
        runner = _ACTIVE_CHILDREN.get((self.store.root, job_id), self.runner)
        return runner.cancel(job_id)

    def _snapshot(self, job_id):
        with _GATE:
            receipt = self.jobs.get(job_id)
            ledger = self._read(job_id)
            cases = self.jobs.request(job_id)["qw2"]["row_ids"]
        slots = ledger["arms"]
        rows = []
        for slot in slots:
            child = self.jobs.get(slot["job_id"]) if slot["job_id"] else None
            slot["state"] = child.state.value if child else None
            if child and child.state == JobState.SUCCEEDED:
                arm_rows = [row.model_dump(mode="json") for row in self.runner.read_evidence(child.job_id)]
                first_error = next((row["reason"] for row in arm_rows if row["status"] in ("ERROR", "FAIL")), None)
                if first_error and slot["error"] is None:
                    code = first_error.partition(":")[0]
                    slot["error"] = {"code": code, "message": first_error}
            else:
                error = slot["error"]
                if error is None and receipt.error is not None:
                    error = receipt.error.model_dump(mode="json")
                reason = f"{error['code']}: {error['message']}" if error else receipt.state.value
                arm_rows = [
                    CaseResult(case_id=case, profile_id=slot["arm_id"], status="NOT_RUN", reason=reason).model_dump(mode="json")
                    for case in cases
                ]
            slot["completed"] = sum(row["output_ref"] is not None for row in arm_rows)
            rows.extend(arm_rows)
        completed = sum(slot["completed"] for slot in slots)
        result = {
            **receipt.model_dump(mode="json"), "arm_ids": list(ARMS), "arms": slots,
            "partial": completed != len(cases) * len(slots),
            "coverage": {"completed": completed, "total": len(cases) * len(slots), "unavailable": sum(
                row["status"] == "NOT_RUN" for row in rows
            ), "completed_arms": sum(slot["completed"] == len(cases) for slot in slots)},
        }
        if not result["partial"]:
            result["manifest_digest"] = sha256(_bytes(ledger["identity"])).hexdigest()
        return result, rows

    def status(self, job_id):
        return self._snapshot(job_id)[0]

    def history(self, job_id):
        if job_id is None:
            runs, skipped = [], 0
            for job in self.jobs.list():
                if not self._path(job.job_id).is_file():
                    continue
                try:
                    runs.append(self.status(job.job_id))
                except LabError as exc:
                    if exc.info.code != "INTEGRITY_FAILED":
                        raise
                    skipped += 1
                except (KeyError, TypeError):
                    skipped += 1
            return {"runs": runs, "skipped": skipped}
        result, rows = self._snapshot(job_id)
        return {"cases": rows, "partial": result["partial"]}

    def export(self, job_id, format):
        return reports.export(self._snapshot(job_id)[1], format)

    def rankings(self, job_id):
        _, rows = self._snapshot(job_id)
        grouped = {arm: [] for arm in ARMS}
        for row in rows:
            grouped[row["profile_id"]].append({**row, "output": self._output(row)})
        return {"arms": [{"arm_id": arm, "rows": grouped[arm]} for arm in ARMS]}

    def _output(self, row):
        if row["output_ref"] is None:
            return None
        path = self.store.child(self.evidence_root, row["output_ref"])
        try:
            return json.loads(path.read_bytes())
        except (OSError, ValueError):
            raise _error("INTEGRITY_FAILED", "The committed case output could not be read.") from None

    def evidence(self, job_id, case_id):
        _, rows = self._snapshot(job_id)
        outputs = {row["profile_id"]: self._output(row) for row in rows if row["case_id"] == case_id and row["output_ref"]}
        if not outputs:
            raise _error("NOT_FOUND", "No committed evidence was found for the case.")
        return {"text": _dataset()[3][case_id], "outputs": outputs}

    def web(self):
        _, rows, sample, _ = _dataset()
        preview = {"columns": list(rows[0]), "rows": rows}
        request = {
            "repo": {"kind": "dataset", "repo_id": sample.repo.repo_id, "revision": sample.repo.commit},
            "config": sample.config, "split": sample.split, "seed": None, "field_map": None,
        }
        entries = [(request, preview)]
        for mapping in (sample.field_map, {"query": "source_text"}):
            mapped = sample.model_copy(update={"field_map": mapping})
            entries.append((
                {**request, "seed": sample.seed, "field_map": mapping},
                {**preview, "sample": mapped.model_dump(mode="json")},
            ))
        return CompareLive(self, LocalPreviewCache(entries), self.store.root)
