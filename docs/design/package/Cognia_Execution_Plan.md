# Cognia — Execution Plan Rev.3 (CKS Rev.5 baseline + AI Workbench & WebUI)

Product display name Cognia is owner-selected; CKS remains the historical design/requirement identifier. Existing `cks-lab` CLI examples are provisional compatibility aliases; preferred new command is `cognia lab`. Package, repository, domain, PyPI and trademark availability are NOT_VERIFIED; no public registration or rename.

Status: proposed scheduling supplement; no implementation, owner approval, provider qualification, Git mutation, or independent review implied. Baseline `CKS_Pre_TDD_Design_Rev5.md` SHA-256 `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`, §§7, 12, 20–27; existing `G0_REVIEW.md`. Preserve every original requirement, invariant, AT/X/MFX case, provenance and deferred disposition. This plan changes sequencing, not normative scope.

## 1. Gates and scope

- Q0: obtain bounded approval for an isolated public/synthetic-only experimental lab, artifact downloads and resource/disk limits; no canonical writes, private data, remote inference, paid compute or arbitrary remote code. Lab may precede full G0 only if explicitly authorized as a separate experiment. Otherwise start after G0.
- W0-A: close/record G0 decisions M-O01–06 and inherited O01–17 as applicable, reconcile DTO-01–08, freeze request/result/port contracts and applicable fixtures, repository/base ref and reviewer. Product TDD starts only within approved scope; all hard blockers preserved. Gold/independent review remains required at applicable gates; no implied waiver.
- QW1: user-runnable model installation and playground WebUI; QW2: dataset comparison lab, comparative runs with recorded evidence, reproducible manifest, per-case report and source highlighting. Both require actual local execution; neither is a product acceptance gate. This is not MVP-A or a G1/G2 pass.
- G1: per-package failing-first, green/refactor/regression and actual conformance; G2: integrated MVP-C and approved gold/security/quality gates; G3 optional adapters separately; G4 release after target-host, recovery, review and approval. Unknown checks NOT_RUN. Never merge main without approval.

## 2. Four-lane resource-constrained baseline schedule

One slot = assumed 4–6 productive hours, not a measurement or promise. Start t=0 only when applicable authorizations and frozen W0 contract/fixture baseline are available. Four independently staffed lanes, one shared contract owner, available local hardware, no blocked downloads, and timely reviewer responses assumed. Intervals [start,end); zero duration is a milestone. QW lab and product tasks can run in parallel. QW user feedback duration (6 slots beginning at QW1, with QW2 evidence reviewed before profile approval) is an assumption, not a deadline or approval. A late result blocks real provider integration, not fake-based independent development; replan when needed. Actual GPU jobs are serialized if only one admitted device.

| Task ID | Task | Lane | Finish-to-start predecessors | Slots | Start–end | Exit |
|---|---|---|---|---:|---|---|
| Q1 | Q1 artifact/runtime foundation | B | Q0 | 2 | 0–2 | Capability probe, revision-pinned fetch, cache, one actual smoke runner |
| Q2a | Q2a dataset/oracle prep | C | Q0 | 1 | 0–1 | Pinned data, sample IDs, source anchors, synthetic hard cases |
| Q2b | Q2b actual comparative smoke | C | Q1,Q2a | 2 | 2–4 | Baseline + two embedding profiles and local LLM; actual evidence |
| Q3a | Q3a install + playground WebUI | D | Q0 | 3 | 0–3 | Basic UI with fakes first, actual inspect/install/chat and cancel on host |
| QW1 | QW1 model playground | milestone | Q1,Q3a | 0 | 3–3 | Owner can install and interact with supported models |
| Q3b | Q3b datasets + compare WebUI | D | Q3a | 2 | 3–5 | Actual data preview, compare, run history, export, feedback |
| QW2 | QW2 benchmark workbench | milestone | Q2b,Q3b | 0 | 5–5 | Owner can compare models and datasets; full lab smoke |
| W1-A | W1-A raw capture | A | W0-A | 2 | 0–2 | MFX01,02,14,15; durable capture/replay |
| W1-B | W1-B authority | A | W1-A | 3 | 2–5 | MFX07,10,12,24,37; CAS/approval/revocation/outbox |
| W2-A | W2-A runtime | B | W0-A,Q1 | 3 | 2–5 | MFX13,31,32,34,35; DAG/fence/admission |
| W3-A-fake | W3-A fake prep | C | W0-A,Q2b | 2 | 4–6 | Parser/pending/FTS tests with fakes |
| W3-A-real | W3-A real | C | W3-A-fake,W1-A,W2-A | 1 | 6–7 | MFX02,17,19,23; evidence vertical slice, CLI smoke, MVP-A |
| W6-fake | W6 fake surface | D | W0-A,Q3b | 4 | 5–9 | Shared facade/SDK/CLI/MCP/security tests; product WebUI read-only facade prep |
| W5-A-fake | W5-A fake prep | B | W0-A,W2-A | 3 | 5–8 | Exact dense, RRF, immutable manifest tests; no integrated pass |
| W3-B-fake | W3-B fake | C | W3-A-real | 2 | 7–9 | Typed IR, comparator, candidate retrieval, pending oracles |
| PROFILE | Feedback/profile selection | owner/reviewer | QW1 | 6 | 3–9 | Provisional 6-slot window; approve candidate profiles based on lab evidence; no G2 claim |
| W3-B-real | W3-B real | C | W3-B-fake,PROFILE | 1 | 9–10 | MFX03–05,09,28,29; actual local adapter conformance |
| W4-A | W4-A | C | W1-B,W3-B-real | 3 | 10–13 | MFX06–10,12,27,30,40; reviewed canonical/Wiki/correction, MVP-B |
| W5-B-prep | W5-B prep | A | W1-B,W0-A | 2 | 5–7 | Dependency closure/full rebuild reference tests |
| W5-A-real | W5-A real | B | W5-A-fake,W3-A-real,W4-A,PROFILE | 1 | 13–14 | MFX16,18,20–24,38; two placements, hybrid/lineage |
| W5-B-real | W5-B real | A | W5-B-prep,W4-A,W5-A-real | 2 | 14–16 | MFX11,36,39; incremental/reindex equivalence |
| W8-prep | W8 prep | D | W6-fake | 4 | 9–13 | Fault/backup/restore/install and benchmark fixtures |
| W6-real | W6 real | D | W6-fake,W8-prep,W5-B-real | 1 | 16–17 | MFX25,33,34; CLI/SDK/MCP parity, actual stdio and UI facade smoke |
| W8-A | W8-A | D | W1-B,W5-A-real,W5-B-real,W6-real | 2 | 17–19 | MFX26,37,38; restore, relocation, purge policy, scale tests |
| QUAL | G2/G4 candidate qualification | all | W8-A | 2 | 19–21 | Run G2 acceptance then G4 candidate review; G1 per-package prerequisites must pass; actual approval or rework can extend |

External zero-slot prerequisites Q0 and W0-A are modeled as satisfied at t=0 **only** for the schedule estimate, not actual authorization. W1 interfaces and W4/W5 contracts are frozen at W0-A; W1-B conservatively waits for W1-A. Internal checkpoints: Q1 ends by Q3a live integration (slot 2); Q2b ends by Q3b live integration (slot 4); QW2 ends before profile approval (slot 9); W6-fake delivers a minimal local CLI checkpoint by slot 6, with live MVP-A CLI smoke in W3-A-real before slot 7. G1 applies per implementation package and must be complete before QUAL. W3-A-real cannot claim MVP-A if the early CLI checkpoint fails; replan. Lab may start earlier under Q0 only while product W0-A is blocked.

The supplied `verify_package.py` rechecks explicit finish-to-start edges, live-integration checkpoints, and A/B/C/D resource overlaps from this table. See generated `package_audit.json` for actual counts. QW1 at slot 3, QW2 at slot 5, candidate at slot 21. Slots are estimated effort windows, not measured throughput. Product lanes may use only frozen interfaces/fakes while profiles are pending. UI development starts against deterministic fakes; actual QW1/QW2 cannot pass before required live integration. Optional PLE agent harness, unsupported architectures, and comprehensive CKS admin UI are outside the Quick Win critical path. Gold, approvals, actual downloads, target-host availability and independent review remain external constraints.

## 3. Quick Win Lab candidates

Initial matrix intentionally small; no latest/best claim. Use model card instructions, distinct model profiles and correct query/document formatting. Suggested first CPU baseline `intfloat/multilingual-e5-small`, then `BAAI/bge-m3` and `Qwen/Qwen3-Embedding-0.6B`; use dense only initially for fair comparison. Local structured generation `Qwen/Qwen3-1.7B` (non-thinking profile) and `Qwen/Qwen3-4B-Instruct-2507`; optional `google/gemma-3-4b-it` if terms and hardware permit. Exact/FTS5 baseline; Kiwi as optional controlled lexical comparison; RRF hybrid; optional reranker only after baseline. No fixed GPU requirement, no forced simultaneous models. Default no remote inference, no fine-tuning. Quantization, tokenizer, pooling, dimension, prompt, engine, revision and weights hash are separate profile attributes; compare quantized profiles separately. Download safetensors or vetted GGUF from approved origins, verify SHA/revision/license, trust_remote_code=False; cached offline execution and isolated lab namespace. Never place private sources in public datasets or upload any test results automatically.

Dataset candidates: MIRACL ko/en annotated retrieval (first 30+30 development queries with fixed candidate pool and all known positives, 1k–5k unique passages as available; explicitly pool-relative metrics, not full-corpus MIRACL scores); KLUE NLI/STS (60 pairs, stratified); KorQuAD 1.0 or KLUE MRC (30 evidence-span questions; preserve character→UTF-8 byte mapping, review licenses); 20 original synthetic CKS critical examples for extraction/conditions/exceptions/contradiction/duplicate/abstention. Public data may have training contamination; not replacement for CKS reviewed gold. Use separate held-out 400+60 source-family grouped 60/20/20 split, manifest freeze before tuning, 40 starter MFX scenario oracles retained separately. Independent reviewer labels and resolves ambiguity. Report denominators and failures, not cherry-picked positives. MIRACL viewer reports legacy script unsupported; prefer pinned data files/TSV qrels and collection or approved Parquet conversion, no enabling arbitrary remote scripts. If unavailable use KLUE MRC/KorQuAD for smoke (not identical retrieval benchmark). Check underlying content license and distribution conditions, especially CC BY-ND.

Source cards (checked 2026-12-12):
- https://huggingface.co/intfloat/multilingual-e5-small
- https://huggingface.co/BAAI/bge-m3
- https://huggingface.co/Qwen/Qwen3-Embedding-0.6B
- https://huggingface.co/Qwen/Qwen3-1.7B
- https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507
- https://huggingface.co/google/gemma-3-4b-it
- https://huggingface.co/datasets/miracl/miracl
- https://huggingface.co/datasets/klue/klue
- https://huggingface.co/datasets/LGCNS/KorQuAD_1.0

## 4. AI Workbench WebUI / Quick Win UX (design, not implementation)

### 4.1 Product boundary and user journey

Owner request: freely experiment with public Hugging Face models, quantizations, datasets and future formats, including Qwen/Qwen4-35B-A3B, unsloth/Qwen4-35B-A3B-GGUF, ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF and google/physical-engineerings-last-exam. These are user-supplied discovery seeds, not certified runtime profiles. Resolve actual revision, files, dependencies, architecture, license/access and compatible engine dynamically; inspect split GGUF and auxiliary artifacts as a unit. No fixed vendor, format or hardware. Do not assume different quantizations have interchangeable weights or shared cache beyond content identity. Unsupported model/runtime is a first-class outcome, never a silent fallback. PLE is a gated complex engineering/agent benchmark: data inspection first subject to access and terms; actual tool-using evaluation requires separately authorized isolated harness and official-compatible scorer. Do not present generic QA score as PLE qualification. The existing initial CKS-specific candidates and 170-case smoke plan remain intact.

Default path: launch local browser → paste Hub URL or repo ID → inspect and choose recommended compatible variant → confirm exact downloads/resource plan/license → install → chat/test → save profile → optionally add dataset → compare → inspect cases → export or annotate. First-run welcome checks runtime, free storage, RAM/VRAM, supported devices, local/online download status, and gives a clear corrective action for missing dependencies. Add optional English/Korean UI locale, keyboard navigation, readable labels, light/dark/system theme, responsive layout; preserve machine identifiers in English. No account needed for local use; gated downloads use the local HF credential store only when user supplies access.

### 4.2 Information architecture (one primary action per page)

| Screen | Basic mode | Advanced mode | Delivery |
|---|---|---|---|
| Home | readiness, recent profiles/runs, Add model, open chat, current jobs | device utilization, disk/cache, alerts | QW1 |
| Models | paste URL or browse Hub metadata, installed/downloaded status, recommended variant, install/load/unload/remove | revision, exact file selection, GGUF/auxiliary artifacts, engine, device placement, memory estimate + measured values, license | QW1 |
| Playground | model picker, chat, stop/retry, clear/new conversation, save settings | temperature/top-p/max output/context/seed, prompt template, engine-specific controls only if supported, two-profile comparison | QW1 basic; QW2 compare |
| Datasets | paste URL, choose config/split, preview rows/schema, select sample count | pinned manifest, column mapping, seeded sample, local JSONL/CSV/Parquet/text import with registered paths, license/gating | QW2 |
| Experiments | choose task, model(s), dataset, quick sample; start/cancel | evaluator, fixed prompt and sampling, fair comparison conditions, repeats, device placement, queue budget | QW2 |
| Results | side-by-side answers/ranked hits, quality/latency/tokens/RAM/VRAM, click source/case, compare failures | filtering, per-case evidence, confidence/pending, warm/cold separation, JSONL/CSV/HTML export, rerun frozen profile | QW2 |
| Jobs / System | global status strip, progress, stop, actionable failures | durable job history, queue, retry, resource locks, runtime diagnostics, redacted logs, cache dry-run cleanup | QW1 basic; QW2 extended |
| Knowledge (CKS) | raw capture/search/source viewer, Wiki and lineage as they become available | staged proposal/review and audit using existing policy-aware facade; not required for QW | W6 fake/real and MVP-A/B/C as permitted; advanced writes only under existing approval rules |

Global chrome: left navigation, top device/offline status, background job indicator, consistent detail drawers; show precise file bytes and free-space estimates before download. No fake percent/ETA if total/rate unknown; show elapsed and stage instead. Simple mode hides parameters rather than limiting capability. Persist only explicitly saved profiles/history with clear retention and reset options. Basic defaults conservative and hardware-dependent; avoid claiming compatibility or measured speed until probe/smoke.

### 4.3 Architecture / replaceable interfaces

Candidate implementation: Python FastAPI application facade + Gradio Blocks mounted for rapid QW screens, subject to G0 dependency/security/Windows lock. Gradio supports mounting into FastAPI (https://gradio.app/docs/gradio/mount_gradio_app, checked 2026-12-12). A later static/TypeScript client is optional only if measured UX needs it. No separate mandatory Node toolchain, cloud, database or reverse proxy for QW. Reuse Engram runtime/artifact APIs if present and qualified; otherwise isolated standalone adapter behind the same port. Ownership/repo not yet approved; no duplicate production runtime or artifact store. UI callbacks, CLI, SDK and future MCP invoke shared typed use cases; no SQL, download scripts, filesystem mutations or inference logic in views. Browser transport is localhost HTTP; durable job receipts are the authority; polling initially, optional SSE with monotonic event sequence/reconnect and bounded logs. Closing browser does not cancel admitted durable jobs; server/worker crash must reconcile state and never invent success. No separate UI-owned scheduler. Store only presentation preferences in browser; run and profile evidence lives in lab namespace.

Proposed lab contract families (freeze at Q0, independent of normative CKS DTOs):

| Family | Commands / queries | Key contract |
|---|---|---|
| Catalog | inspect, plan_download, list_artifacts | validated Hub ID/revision; typed capability/compatibility/size/access warnings |
| Artifact | install, verify, unload, remove, prune_plan | explicit immutable download plan digest, idempotency, resource admission; reference-safe removal |
| Runtime | capabilities, doctor, load, generate, stop | profile_id, revision, engine/device, supported params, streamed events, usage; cancel fence |
| Dataset | inspect, register, preview, freeze_sample | typed config/split/row_id/field mapping, bounded preview, pinned manifest, seed |
| Experiment | create, compare, status, cancel, retry | immutable run spec and input hashes; evaluator version, budget, deterministic fixture mode, no silent substitutions |
| Evidence | get_run, list_cases, export, annotate | authorized run refs, actual metrics or NOT_RUN, source anchors; annotations not canonical approvals |
| System | capacity, jobs, cache_plan, logs | redacted diagnostics and capacity/ownership checks; no arbitrary shell |

Each mutation uses idempotency key, authenticated local actor and server-derived namespace; error includes stable code, stage, retryable, safe message and suggested action. Explicit job states PLANNED/QUEUED/RUNNING/CANCEL_REQUESTED/SUCCEEDED/FAILED/CANCELLED/INTERRUPTED; no terminal success before evidence commit. CKS operations through existing Rev.5 §22 facade, Result envelope, pagination, permissions and review/approval semantics, not these lab DTOs. UI never accepts actor/role override or raw model-generated privileged command. Cross-client logical parity for common actions; optional UI-only view state.

### 4.4 Installation / resources / safety

Reuse huggingface_hub dry_run, revision and filtered cache APIs (https://huggingface.co/docs/huggingface_hub/en/guides/download, checked 2026-12-12). Show cached vs new bytes, required disk reserve, exact revision, license, selected files and runtime requirements before confirmation. Only approved origins and permitted formats, no trust_remote_code, pickle or arbitrary dataset loading scripts by default; no execution of repo README commands. Validate Hub host/ID and redirects; registered local roots; path traversal/symlink/archive protections. Treat model and dataset contents as untrusted, render escaped, no active HTML/script, no arbitrary tool execution. No third-party telemetry/automatic upload, no remote inference or paid services without approval; offline mode prevents egress. Use 127.0.0.1 by default, random session credential or authenticated local session, Host/Origin checks, CSRF for mutations, restricted CORS, no Gradio public share links, no raw filesystem browsing or unrestricted static files; external/LAN exposure deferred pending separate security approval. Do not display HF tokens or store them in logs/export. Per-job admission, GPU serialization when required, graceful cancel and actual unload, protect pinned models and active runs from cache deletion. Explicit estimates vs observed usage; do not treat MoE active params as total weight memory. Stop on incompatible engine, missing auxiliary file, missing access, integrity failure, unsafe inputs or insufficient capacity. Browser refresh resumes job view; interrupted download can resume/retry only if supported by underlying tool and verified; otherwise restart safely. Large files outside Git. No canonical writes from lab.

### 4.5 Failing-first UI acceptance fixtures (additional; do not replace R/AT/X/MFX)

| ID | Phase | Observable pass oracle |
|---|---|---|
| UI01 | QW1 | Fresh local launch opens correct URL, doctor shows actual host state and useful remediation; no external share |
| UI02 | QW1 | Valid HF URL and repo ID resolve equivalent revision; malicious URL/path rejected before egress |
| UI03 | QW1 | Download preview exact selected files/cache/disk estimate; cancel dialog performs no download |
| UI04 | QW1 | Download verified allowed small fixture/model; rerun reuses cache; wrong hash/partial state never marked installed |
| UI05 | QW1 | Supported actual local model produces streamed response and measured usage; unsupported model is visibly blocked |
| UI06 | QW1 | Refresh/reconnect shows same job; cancel/late completion fence, safe unload and no GPU over-admission |
| UI07 | QW1 | Gated/insufficient storage/unsupported engine errors offer correction; no secret in browser response/log/export |
| UI08 | QW1 | Simple flow from Hub URL to chat with no mandatory advanced settings; keyboard path and localization smoke |
| UI09 | QW2 | Dataset config/split preview, deterministic sampled manifest, explicit column/oracle mapping; gated data remains blocked |
| UI10 | QW2 | Actual baseline, >=2 embedding profiles and >=1 local LLM compared using same frozen sample; failures and denominators visible |
| UI11 | QW2 | Per-case source resolution and metrics provenance; export/rerun match original manifest; edits create new run |
| UI12 | QW2 | Active/pinned artifact deletion refused, prune preview only removes eligible references; no outside-path deletion |
| UI13 | QW2 | Offline cached run succeeds with network denied; malicious content rendered inert; unauthorized mutation/CSRF rejected |
| UI14 | QW2 | Profile feedback remains experimental; cannot bypass CKS policy/approval or upload data |
| UI15 | W6 | CLI/UI/SDK equivalent logical results through frozen CKS facade; MCP limited to authorized original surface |
| UI16 | W6/W8 | UI read-only source/Wiki/lineage enforces current policy; staged edits, where approved, use distinct reviewer and digest; no direct commit |

First tests: fake Hub catalog, manifest and runtime; then actual lightweight supported model and sample dataset; finally optional large/complex user-supplied models with real device evidence. Browser integration tests and keyboard smoke on target host; dependency lock and vulnerability/license review before release. All UI01–16 currently NOT_RUN. QW1/QW2 require actual local runnable flows, not screenshots or fakes only. Optional PLE harness isolated from network, secrets, host files and canonical authority; separately approved resource/time limits, verifier and license; not a QW blocker. Use feedback from QW1 onward, do not block fake-based product lanes. Product G1–G4 remain independent.

### 4.6 CLI and original smoke criteria

Proposed CLI (not implemented): `cks-lab doctor`, `cks-lab fetch --profile ...`, `cks-lab search --dataset ... --profiles ... --query ...`, `cks-lab extract --profile ... --case ...`, `cks-lab compare --suite smoke --offline`, `cks-lab report --run ...`. Required local WebUI and equivalent CLI: choose dataset, model, chunk profile, query, inspect exact/FTS/dense/hybrid ranked results side by side; click original evidence; show structured atom, condition/exception, relation and pending/abstain; export per-case JSONL and HTML/CSV report; accept/reject/uncertain feedback as experiment annotations (never canonical approval). Run selected model pairs serially under resource admission; OOM or unavailable provider = fail/NOT_RUN as appropriate, no silent fallback. Model weights and raw datasets outside Git, small manifests and permitted synthetic fixtures in Git.

Full QW2 completion: runnable local workflow on an actual available host; one model-free baseline, >=2 actual embedding profiles and >=1 actual local LLM for structured extraction, actual sample comparisons with commands and output artifacts, source resolution, explicit missing/failed cases and reproducible offline run. If hardware prevents these, report partial and do not declare QW complete. No specific performance/quality target is fabricated for smoke; compare and inspect. G2 remains Rev.5 targets: extraction recall >=.98 precision >=.95; relation macro-F1 >=.90 duplicate F1 >=.95; critical condition/exception/evidence integrity 100%; zero critical false merges/unauthorized results; Recall@20 >=.95, nDCG@10 >=.85, exact ID >=.99. 10k/100k workload, 2/8/32 partitions, 1/2/4/8 admitted workers, >=3 repeats and latency/resource reports under approved target conditions; SLO provisional FTS p95 <=300ms and hybrid <=1.5s at 100k, not a lab assertion.

### 4.7 Cognia ownership and reusable experiment boundary (Rev.3)

Cognia is the standalone product identity. Workbench owns experiment UX, run specs, comparative evaluation and experiment-only evidence; CKS owns authority, semantic compiler, canonical Wiki, retrieval and policy. Runtime and artifact capability belong to Engram **if** a compatible existing service can be verified; otherwise use a minimal local adapter behind the same port, not a second production package manager. PeerHub orchestration and ContentFlow ingestion are optional adapters, not QW prerequisites. No existing repository has been inspected in this finalization; ownership/installation paths and dependency APIs remain proposed pending M-O05. UI, CLI and SDK share use cases; MCP exposes only originally authorized CKS operations, not an arbitrary runtime/agent shell. Interface evolution is additive/versioned with migration and replay tests; unknown capability => explicit UNSUPPORTED. Namespaced model profiles are references, not copied weights. Canonical authority may consume an approved immutable profile reference, never an experiment annotation as approval.

### 4.8 Artifact plans, repeatable experiments and UX stop conditions

**Inspect → plan → confirm → acquire → verify → register → load → smoke → ready.** Plans contain repository kind/ID, immutable commit, exact ordered files (including shards/auxiliary dependencies), byte length, digest and digest source (trusted expected hash vs locally computed identity), license/access, adapter version and capability requirements. Never claim upstream integrity from a locally computed hash alone. Separate download consent from execution consent; changed revision/file selection/license/size invalidates confirmation. For gated assets surface official access instructions, do not bypass gating. Keep partial files unregistered; reserve staging + final + runtime/scratch bytes, reconcile stale leases, and reuse content-addressed objects only when integrity and policy allow. No automatic cache prune. Show bytes and GiB consistently, CPU/RAM and GPU/VRAM independently; MoE total, active parameters, auxiliary tables, context/KV, workspace and backend support all contribute. Do not promise fit from weight size. User-provided seeds remain NOT_RUN until exact runtime compatibility and real smoke; unsupported variants are visible, not downgraded silently. Separate artifact availability, installation, loading, and qualification badges.

Immutable run spec: run ID, task, profile(s), dataset revision/split/sample IDs+hash, prompt/template version, seed, max output/context, evaluator version/oracle, budget, network policy, artifact plan refs, runtime/device and comparison policy. Case result: case ID, input ref, output/evidence ref, status PASS/FAIL/NOT_RUN (with reason), observed metrics with unit/denominator, elapsed, peak RAM/VRAM or explicit unavailable, retry attempt. Keep errors separate from incorrect predictions; report both scored coverage and all-case failures. For profile comparisons match corpus, task, prompt and evaluator; capture actual seed support, warm/cold, quantization, placement and engine. Do not label runs comparable when these differ without an explicit comparison axis. Never substitute unavailable provider or omit failed rows. Fixed sample and pinned versions for reruns; nondeterministic output may differ, so verify manifest identity and tolerances, not guaranteed byte-identical inference. Holdout remains sealed from tuning. Export versioned JSONL/CSV plus safe HTML with input/provenance refs and redaction; no credentials or unauthorized content. Retention follows namespace policy.

Job transition candidate: PLANNED→QUEUED or CANCELLED; QUEUED→RUNNING or CANCELLED; RUNNING→SUCCEEDED/FAILED/CANCEL_REQUESTED/INTERRUPTED; CANCEL_REQUESTED→CANCELLED/INTERRUPTED; INTERRUPTED→FAILED or a new retry attempt with a new fence. Terminal states immutable; retry creates new attempt linked to original, with original manifest and renewed admission. Success only after evidence commit under current fence; late results rejected. Persist job state + evidence receipts, reconcile at startup; browser reconnect fetches durable state and last sequence, never triggers duplicate start. Per-job RAM/VRAM/disk/network/time caps; queue on temporary contention, fail with actionable reason on impossible request. Single GPU permits serial admitted inference; downloads may be independent only within bandwidth/disk budgets. Cancellation and cleanup never delete shared/pinned assets. Stop/cancel actions are available in every running view.

Quick Win UX targets (proposed, not measured): first-run launch→paste→inspect→confirm→chat with no advanced settings and at most five primary actions after readiness; keyboard-accessible focus and labels; progress uses actual bytes/stages; actionable errors distinguish license, access, compatibility, capacity, integrity, offline and interrupted states. Basic/advanced share persisted run spec; defaults must be explicitly materialized in the run manifest. Localhost only by default; session authentication, Host/Origin allowlist, CSRF, no token in URL/log, no public share or unbounded uploads, allowlisted HF origin/redirects and no arbitrary remote code. Preview unsafe model/dataset text as inert data. Privileged PLE agent execution is a separate opt-in post-QW adapter with sandbox, no host secrets, approved tool allowlist, official-compatible evaluator and quota. Inspect-only PLE is not an agent score.

Additional TDD oracles (all NOT_RUN; first red before implementation):

| ID | Phase | Observable pass oracle |
|---|---|---|
| UI17 | QW1 | Alter revision/files after plan confirmation; reject stale consent, require new plan, no bytes fetched under old consent. |
| UI18 | QW1 | Missing GGUF shard/auxiliary or unsupported architecture: no READY; list reason; no implicit fallback. |
| UI19 | QW1 | Simulated RAM/VRAM/disk shortage queues or blocks before allocation; actual smoke records device/peak; no fabricated fit. |
| UI20 | QW1 | Concurrent clicks/reconnect reuse idempotent receipt; crash/late completion cannot overwrite terminal or revoked attempt. |
| UI21 | QW2 | Freeze sample and comparison spec; change seed/model/evaluator creates new run; failed/unscored cases visible in denominator. |
| UI22 | QW2 | Export/rerun preserves manifest, redaction and explicit unavailable metrics; no live credential or private ref leakage. |
| UI23 | QW2 | Gated dataset denied until approved credential/terms; inspect-only cannot emit official PLE score or execute tools. |
| UI24 | W6 | Experimental feedback and profile promotion remain separate; unauthenticated or stale policy canonical mutation denied. |

## 5. Evidence and feedback loop

Per run: revision and SHA, OS/runtime/device, model and dataset pinned revisions/hashes/license, source family/split, query/fixture IDs, seed, configuration, commands, output references, numerator/denominator, latency, peak RAM/VRAM, tokens, abstentions, retries, FAIL/PASS/NOT_RUN and reason. Freeze lab dev inputs for comparisons; preserve held-out independence. Use owner observations as versioned change requests; classify as profile-only, adapter contract, or architecture change. Profile-only may change without product schema changes; contract changes require contract-owner review, versioned migration and re-run of affected TDD. No unchecked changes to release requirements. Strict red/green/refactor evidence and independent review on implementation packages. No main merge or external dispatch without approval.

Status: updated local execution-plan supplement only. Rev.5 SHA-256 verified unchanged. Existing CKS candidate cards previously checked; user-supplied new seeds are not qualified. Schedule precedence and lane capacity statically checked; new UI design, downloads, local inference, UI01–24, lab, product TDD, gold and G1–G4 qualification NOT_RUN; G0 OPEN. No Git mutation or independent review. Q0 and product G0 remain distinct approval scopes. All added scope/timing/framework decisions are proposals, not authorization.


## 6. Release handoff

Read `README.md`, Rev.5 §§20–27, `G0_REVIEW.md`, then this plan. Reproduce `verify_package.py` and original audit scripts. G0 and Q0 are separate recorded approvals; name selection is not implementation/data authorization. G1 per-package qualification precedes integrated G2; G3 optional; G4 candidate is not release approval. No main merge. `package_audit.json` records static evidence only.
