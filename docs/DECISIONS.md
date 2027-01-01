# Cognia decision register (canonical)

Normative baseline: `docs/design/package/CKS_Pre_TDD_Design_Rev5.md` (SHA-256 `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`, immutable), `G0_REVIEW.md`, `Cognia_Execution_Plan.md` Rev.3. This file records decisions only; it never restates or weakens requirements. All R/AT/X/I/G/C/O/MFX/UI IDs keep their original meaning.

Evidence of approval: owner answers in the lead Claude Code session, 2026-12-12 (structured question, four items). No signed document exists; "APPROVED (session)" means exactly that.

## Gates

| Gate | Status | Scope / limits | Evidence |
|---|---|---|---|
| Q0 lab | APPROVED (session) 2026-12-12 | Isolated lab, public/synthetic data only. Public Hugging Face model and dataset downloads are allowed. Gated downloads require an operator-supplied credential kept outside the repository. No remote inference, paid services, `trust_remote_code`, pickle/remote dataset scripts, automatic upload or canonical writes. Select the data root outside Git with `COGNIA_HOME` (default `~/.cognia`). Disk cap 300 GiB. | Owner approval recorded. |
| G0 | PARTIALLY CLOSED | M-O01, M-O05 approved; M-O04/M-O03/M-O06 accepted as bounded risk (below). Gold, retention, independent human review remain OPEN blockers for G2/G4. | owner answers |
| G1 | NOT_RUN | per package | - |
| G2/G3/G4 | NOT_RUN | - | - |

## G0 register (Rev.5 §26.3, G0_REVIEW §2)

| ID | Decision | Status |
|---|---|---|
| M-O01 | Reference host: Windows 11 Pro for Workstations, RTX 3060 12 GiB (driver 610.88), 32 GiB RAM, 12 logical cores, NTFS volume. CPython 3.12 in the uv project environment. Lock: `uv.lock`. GPU optional for core tests. | APPROVED (session) |
| M-O02 | Deterministic fakes for all contract tests. Real local providers chosen from QW lab evidence; no cloud fallback. | OPEN (profiles via PROFILE task) |
| M-O03 | Synthetic/public-only lab namespace; deny egress for product; no automatic purge. Production retention/hold/key custody NOT approved; protected data admission forbidden. | BOUNDED RISK ACCEPTED; production policy OPEN |
| M-O04 | G1 engineering reviews by independent AI peers distinct from the implementing author (PeerHub cx/ag, or a separate Claude subagent). 40 starter MFX cases retained. Human 460-case gold labeling and independent human verdict OPEN; G2 quality claims blocked. | BOUNDED RISK ACCEPTED; gold OPEN |
| M-O05 | Repository `github.com/greatgc-flow/cognia`. Standalone Cognia package. `main` = docs-only baseline; code on feature branches; merges to `main` once the checks have passed (owner, 2026-12-26; before that only with approval). Lead session is the single contract owner. | APPROVED (session) |
| M-O06 | Rev.5 §22.3/§25.3 provisional SLOs retained (FTS p95 <=300 ms, hybrid p95 <=1.5 s at 100k); not lab assertions. | BOUNDED RISK ACCEPTED; measurement NOT_RUN |
| O01–O17 | Inherited; open unless a row above resolves them. | OPEN |

## Stack (owner-approved 2026-12-12, session)

- Web: FastAPI + uvicorn + vanilla HTML/JS (no Gradio, no Node toolchain). Localhost `127.0.0.1` only.
- Artifacts: `huggingface_hub` (revision-pinned plans, filtered downloads).
- GGUF runtime: prebuilt `llama.cpp` `llama-server` (official GitHub release, version + SHA-256 pinned in repo manifest).
- Safetensors runtime (optional extra): `transformers` + `torch` CUDA, `trust_remote_code=False`.
- Cognia has no runtime imports from sibling projects. Small patterns may be reused with attribution. The reference environment uses Engram's portable Python.

## Contract issues DTO-01..08

Status OPEN until `docs/contracts/` freeze lands on the core branch; each resolution is recorded there with its vector file hash.

CONFIRMED by owner 2026-12-13 (was PROVISIONAL 2026-12-12): lead accepts the A1 candidate resolutions in `docs/contracts/CKS_CONTRACTS_W0.md` (lane/a1-cks-contracts bbe9269), summarized:
- DTO-01 cursor is opaque and requires a pinned snapshot, never "latest".
- DTO-02 results v1.1 with closed-enum structured warnings; 1.0 SearchResponse string warnings kept as legacy.
- DTO-03 closed set of 18 error codes (17 + non-retryable HTTP 409 `APPROVAL_MISMATCH`, frozen in merged A1 `contracts/cks/v1/operations.json` blob ed7a01d) with fixed HTTP status + retryable flag; retry_after_ms only when retryable; hidden objects -> NOT_FOUND.
- DTO-04 RefV1 adds approval/receipt/backup/report kinds; opaque ids (no `/` or newline), revision >= 1, lowercase namespace ids.
- DTO-05 envelope idempotency_key required on all 12 mutations, forbidden on reads; actor/policy_epoch/base_revision only in service-set trusted_context.
- DTO-06 patch ops closed (set_title, set_text, reorder_items); typed lineage edges per Rev.5 §21.2; separate 8-relation semantic space.
- DTO-07 per-operation allowed statuses; ACCEPTED requires job_id, PENDING_REVIEW requires proposal; cancel OK => CANCELLED; CANCELLED errors map to HTTP 409 with retryable=false; successful lab status/cancel receipts return HTTP 200.
- DTO-08 kb_propose maps only to patch/correct staging; kb_evidence maps to trace; restore requires verify_only and returns activated=false.
- Timestamps UTC `Z`; standard JSON Schema regex semantics; context max_tokens <= 32768; contracts/ force-included in the wheel; generator moves under `tools/`; ports go to `src/cognia/contracts/ports.py`.

LEAD DECISION (PROVISIONAL, 2026-12-13): D6 `cognia kb init` returns a stub-local receipt validated against the frozen generic A1 envelope (A1 defines no init operation); finalize or remove when the contract is locked. Owner confirmation pending.

## Change log

- 2026-12-12: register created; Q0 approved; G0 M-O01/M-O05 approved; M-O03/M-O04/M-O06 bounded risk accepted; stack approved.
- 2026-12-12: DTO-01..08 were PROVISIONAL per the A1 candidate, with owner pre-authorization.
- 2026-12-13: owner confirmed DTO-01..08 and the A1 freeze entries (merged A1 at dev 29899ae incl. d843d1e): 18 error codes, typed correction anchors rejecting path-like ids, verified receipts, MFX10 application effects oracle. Deferred by owner: Playwright browser harness (browser-less tests + manual records until D5/U1), cuda12 runtime pin (backlog).
- A5 (PROVISIONAL, pending owner): reads fail closed while any external deny-ledger partition intersecting the effective scopes of the reader has an unapplied revocation.

## D5 compare composition and lab HTTP mapping - OWNER RATIFIED, 2026-12-14

OWNER RATIFIED (2026-12-14): compare job state CANCELLED maps to HTTP 409, error retryable=false.

- CLI and guarded Web share one durable offline compare job. Its parent receipt links four singleton Q4 jobs run serially in this order over the same frozen cases: `lexical` (lexical baseline), `e5-small` (multilingual-e5-small), `bge-m3` (BGE-M3), and `llm-extract` (QW1 local extraction).
- Arm cancel stops only the targeted arm. Job cancel closes dispatch, cancels pending arms and signals the active arm. Both preserve committed evidence and report partial coverage when required outputs are missing.
- Successful lab status and cancel receipts return HTTP 200, including receipts in CANCEL_REQUESTED or CANCELLED state. A successful cancel returns state CANCELLED. A CANCELLED error is non-retryable. CKS envelopes and mappings stay unchanged.

| Lab error | HTTP |
|---|---|
| DUPLICATE_CASE | 400 |
| INVALID_MAPPING | 400 |
| SPLIT_MISSING | 404 |
| CANCELLED | 409 |
| SAMPLE_MISMATCH | 409 |
| UNPINNED | 422 |
| UNSUPPORTED_FORMAT | 422 |
| INTERRUPTED | 503 |

- Owner gates OPEN: approved X-ASSETS pins, a manual browser slot, and authorization for D2/D4/Q4 changes. Playwright remains deferred.

## D8 cursor binding and expiry (OWNER APPROVED, 2026-12-14)

- Bind each search or trace cursor to the authenticated principal, concrete manifest ID, current policy epoch, expiry, and continuation position. Use a versioned SHA-256 digest of the canonical operation, namespace, effective scopes, and query or traversal arguments excluding the cursor, so a continuation cannot change the result set. (Rev.5 lines 460, 556, 1386)
- Issue an unpadded base64url token carrying a random handle, expiry, and HMAC-SHA-256 tag. Verify the tag in constant time and keep the immutable binding and continuation server-side under the handle, so the token exposes neither result IDs nor query state. (DTO-01, Rev.5 line 460, candidate schema lines 1155–1159 and 1233–1237)
- Generate a dedicated 32-byte secret in local facade process memory. Rotation or restart replaces the key and clears cursor records, so previous tokens return `CURSOR_INVALID` / 400 and clients restart at page one. (Rev.5 lines 460, 1452)
- Use a fixed **300-second** TTL from first issue, checked against an injectable service UTC clock. Continuations keep the original expiry. At `now >= expiry`, or if the pinned manifest is retired or its lease ends sooner, return `CURSOR_EXPIRED` / 410. A newer publication alone leaves a usable pin intact. (Rev.5 lines 470, 655, 1452)
- Principal, query digest, or requested manifest mismatch, tampering, decoding failure, and a continuation naming `latest` all return `CURSOR_INVALID` / 400. Check the token and bindings before looking up the pin. A cursor-free first page may use `latest`; resume with the concrete manifest returned by that page. (DTO-01, Rev.5 lines 460–470)
- A policy epoch change returns `CURSOR_EXPIRED` / 410. Current denial takes precedence over cursor errors. At final serialization, recheck A5 authorization and return `DENIED` / 403 for a revoked principal, or the ordinary `NOT_FOUND` / 404 response where existence is hidden. Emit zero protected IDs, including in metadata and cursors. (Rev.5 lines 470, 556, 1450)
- Every rejection above has `retryable=false` and omits `retry_after_ms`. For cursor errors, restart at page one. For denial, restart only after access is restored. (DTO-03, Rev.5 line 470)
- Follow-ups: multi-process continuity, rotation-key overlap, and clock rollback; D8 race follow-up in `D8.followups.md` (historical brief outside the clone).

## O-F partial (OWNER APPROVED, 2026-12-14)

This PC is the IMP-9 NTFS drill host; synthetic data only; the only process kill allowed is of a test-spawned child. Fixture volume: private-storage fixtures under `%LOCALAPPDATA%\cognia-tests` (C: NTFS); OWNER CONFIRMED 2026-12-14 that the C: fixture volume is covered (no drive-letter restriction). Remaining O-F items (Pyright, POSIX, offline install, benchmark host, RPO/RTO etc.) stay owner-gated.

## O-C persistence and lifecycle - OWNER RATIFIED, 2026-12-14

Owner approved the lead's recommended options as implemented (session prompt 2026-12-14). These replace the PROVISIONAL markers they name.
- Evidence watermark (IMP-3, dev 1bf46b3): contiguous watermark; a late lower revision records its generation without a pointer swap (`swapped=False`); migration 6 backfills historical commits so the watermark cannot stall after upgrade.
- M2 storage identity (design A) and supported filesystem: Windows/NTFS. POSIX is out of scope until a separate owner decision (O-F).
- D6 `cognia kb init` (owner clarified 2026-12-14): configured init returns the stub-local receipt validated against the frozen generic A1 envelope; unconfigured init must not claim success: generic FAILED/UNAVAILABLE envelope, nonzero exit, request id preserved (IMP-11). No contract change.
- A4 publication intent and A5 deny-ledger ordering (fail closed while an intersecting partition has an unapplied revocation): as merged in IMP-3/IMP-17.
- Sole startup owner: IMP-7 namespace authority binding (dev 858e705).
- Owner guidance 2026-12-14: reviews block only on realistic failure paths within the threat model; extreme races, crash windows and hostile local writers are follow-ups.

## IMP-8 legacy generations (OWNER DECISION, 2026-12-14)

Pre-release and synthetic-only: no compatibility for generations or partitions published before the IMP-5 content verifier. A partition without an IMP-5 verification record is never carried into a successor and never served by `lookup_pinned`; both fail closed with a "rebuild required: re-ingest from source" report. No deletion, no silent rebuild, no raw recovery via capture store or receipts. Owner chose option A over full legacy recovery (round-2 IMP-8 review).

## E2 evidence service provisioning and capture authorization order (OWNER APPROVED, 2026-12-15)

Owner approved the lead's recommendation (session prompt 2026-12-15) after E2 fix2 stopped on two missing prerequisites. No change to `src/cognia/contracts/` or frozen CKS envelopes; the seam stays `application/evidence.py::load_local_config` / `LocalConfig`.
- Provisioning source: one TOML service file, provisioned by the operator independently of the CLI. Location: the `COGNIA_SERVICE_CONFIG` environment variable when set, else `%LOCALAPPDATA%\cognia\service.toml`. The file must not lie inside any registered import root or the data root. Parse with stdlib `tomllib`.
- Entries: `[[evidence]]`, keyed by `service_root` (canonical absolute path). Fields: `namespace`, `actor`, `scopes`, `role`, `policy_epoch`, `policy` (binding to an existing built-in D8 policy), `root_id`, `import_roots` (name -> absolute existing directory), `profile = "builtin-local"` (deterministic built-in parser/renderer, no model calls).
- Lookup: canonicalize the requested data root and match exactly one entry. Missing file, no entry, duplicate entries or any invalid field fail closed to the existing `UNAVAILABLE` result; never log file contents or paths outside the request.
- CLI arguments and namespace strings are request selectors only; they never supply identity, scopes, policy or root registration.
- Capture authorization order: resolve the actual source (or the idempotent replay ref) and authorize it with the service identity, D8 policy and epoch before staging raw bytes or writing any source revision, receipt or outbox event. A denied ingest leaves capture state unchanged. Planning stays inside the existing capture writer (`application/ingest.py`, `storage/capture.py`, scoped grant to lane E2); scoped origin IDs, revision selection and replay/conflict semantics are unchanged.
- Amendment (lead, 2026-12-15, within the owner approval above): no concrete D8 policy existed to bind, so the provider registers one static name, `local-evidence`, implemented in `application/evidence_config.py` against the existing `guard.Policy` protocol. Default-deny unknown names, actions and ref kinds. Every check requires the configured actor and epoch, and every ref the configured namespace. Role `owner` permits `capture`, `doctor`, `status`, `search`, `trace`; role `reader` permits only the four reads. Each route admits only the ref kinds it consumes or returns (capture: `source_version`, `receipt`). D8 scope admission and scoped evidence lookups are unchanged.

## Owner gates X-MCP-PIN, QW2, X-PROFILE, X-LABELS (OWNER DECISION, 2026-12-17)

Source: owner answers in the lead session 2026-12-17, choosing the recommended option in each case from the decision memo `dec-gates-1217.out.md` (historical brief outside the clone, read-only Codex review of `dev` at `408045d`).

- X-MCP-PIN: adopt the official Python `mcp` SDK for local stdio. The lead verifies host compatibility and the lock, then adds one exact stable version and an explicit protocol pin as a runtime dependency before D9. Landed 2026-12-17: `mcp==2.3.0` (requires Python >=3.10; latest stable on PyPI), `uv.lock` regenerated. Protocol pin is set in D9. Refreshed 2026-12-23: `mcp==2.4.1`, still one exact stable version; the protocol pin is unchanged.
- QW2 / D5 dataset: freeze the C1 20-case synthetic set for the first four-arm offline comparison (lexical, multilingual-e5-small, BGE-M3, QW1 extraction). A public MIRACL ko/en run needs separate owner approval after license and pin checks. The owner personally performs the browser walkthrough (inspect arms, follow evidence, export, rerun offline, annotate).
- X-PROFILE candidate: GPU0 llama.cpp b13171 Windows CUDA + Qwen3-1.7B Q4_K_M on 127.0.0.1 with a frozen non-thinking extraction prompt, plus CPU `intfloat/multilingual-e5-small` (safetensors, bundled tokenizer, mean pooling, `query:`/`passage:`, normalized 384-d). This is the preferred candidate for QW2; exact pins (revisions, hashes, device limits) need owner approval after QW2 results. Any missing asset download or `torch` extra install needs separate authorization.
- X-LABELS: two fresh, independent cx sessions with no implementation authorship each draft the 40 Rev.5 §24.1 starter oracles (S3's six semantic cases first) before live product probes; the owner adjudicates only disagreements. Labels stay separate from held-out gold.
- X-LABELS frozen 2026-12-17: `docs/labels/x-labels-starter-v1.md` (40 cases; 30 agreed by both blind labelers cx.effort/cx.deepthink, 8 resolved to the reading closer to Rev.5 §24.1 per reconciliation, MFX08 and MFX11 adjudicated by the owner). Lead-owned and immutable once used by live probes; changes need a new version and owner approval. Working files: `xlabels-1217.*` in the brief archive (`_pkg/archive/202612/`, lead's PC).

## QW2 second HF arm: e5-large replaces bge-m3 (OWNER DECISION, 2026-12-18)

`BAAI/bge-m3` @5617a9f main ships only `pytorch_model.bin` (pickle) and ONNX; the product rejects pickle, so it cannot be acquired. Owner chose `intfloat/multilingual-e5-large` (MIT, official `model.safetensors`, 1024-d, mean pooling, `query:`/`passage:` prefixes, L2) as the third arm, replacing `bge-m3` in the DECISIONS:64 order (`lexical`, `e5-small`, `e5-large`, `llm-extract`). Precondition: fix the planner rejecting e5-large @3d7cfbd as one GGUF-less "default" variant (suspected cause: `onnx/model.onnx_data` external-data file). Alternatives declined: 3-arm run; community `refs/pr` safetensors conversion of bge-m3.

## First-run storage errors: STORAGE_UNAVAILABLE (LEAD DECISION, 2026-12-18)

QW2 real-run setup showed that a missing namespace registry or a data root under an ancestor writable by other users surfaces as `error INTERNAL` with no action. Decision: add the additive error code `STORAGE_UNAVAILABLE` (contracts/lab.py ERROR_CODES). CLI, Web and MCP map storage `NotFound`/unsafe-root failures to it with a safe action (use the default private data root under the user profile, or fix the named directory's permissions), never raw paths of other users or secrets. On a fresh install with the default private data root, Cognia provisions its own registry (no manual mkdir). Security rules (private ACL check, no follow of links/junctions, import-overlap exclusion) are unchanged.

## X-PROFILE approved: first local runtime profile (OWNER DECISION, 2026-12-20)

The owner approved the recommended X-PROFILE settings on 2026-12-20, superseding the 2026-12-17 candidate.
- LLM: Qwen3-1.7B Q4_K_M on llama.cpp b13171 (Windows CUDA 13), GPU0 only, 127.0.0.1, ctx 4096, temperature 0, seed 7.
- Embedding: CPU `intfloat/multilingual-e5-small`, 384-d. `multilingual-e5-large` stays a QW2 comparison arm only.
- Limits: VRAM cap 8 GiB, RAM cap 12 GiB (ceilings, checked against free-RAM estimates); fail closed, no CPU or cloud fallback.
- Pins: model revisions and SHA-256 come from the QW2-recorded run (packet A1/A5), supplied by the lead (NM1 fix brief `w8-nm-profiles.fix1.md`); no new download.
- Prompt: the S3 WF02 M04-05 extraction prompt is a new frozen prompt, approved together with the S3 review; its hash is recorded through P1.
- P1 (`runtime/profiles`, NM1 nm-profiles) implements the profile; S3 may start after P1 merges.

## Owner pending list resolved: all recommended options (OWNER DECISION, 2026-12-21)

On 2026-12-21 the owner approved the eleven recommended Cognia options below.
- X-PROFILE final pin (P1/S3): the 2026-12-20 profile stands; the owner authorized downloading the pinned `intfloat/multilingual-e5-small` @`614241f622f53c4eeff9890bdc4f31cfecc418b3` (done 2026-12-21 to `_pkg/downloads/e5-small-614241f/`, file SHA-256 equal to HF LFS ETags). The profile is final once the NL1 live conformance passes on host GPU0. Lead live/GPU use is authorized when resources are free and other processes are not affected.
- X-REVIEWER: one independent human reviewer with no implementation authorship; owner to name the person and slot (pending the name only).
- X-ASSETS / D2 / D4 / Q4: comparison pins Qwen3-1.7B Q4_K_M, multilingual-e5-small and multilingual-e5-large are approved as lawful local assets; one 30-minute manual browser walkthrough slot by the owner (time pending).
- X-POLICY and X-SLO: the lead drafts from the current PROVISIONAL dev values and V2 measurements; the owner approves the drafts before G2/G4.
- X-GOLD: starts after X-REVIEWER is named. X-OPTIONAL: G3 stays deferred.
- Ratified: lead merge decisions past the review-round limit under the 2026-12-13 dev grant (the `_pkg/briefs/w8-*.merge-decision.md` files, audit High 1); A4/A5 PROVISIONAL safety decisions as implemented; CANCELLED->409 mapping and the D6 init stub as implemented; M2 storage identity design A with the Windows/NTFS-only threat model.
- Unchanged: X-RELEASE-REVIEW stays an owner gate at G4. X-RELEASE and X-MAIN were owner gates too until the owner's decision of 2026-12-26 (last section): passed checks now suffice.

## Policy/SLO defaults, NC1 scope cut, cx cap, X-REVIEWER provisional, browser walkthrough (OWNER DECISION, 2026-12-21)

The owner approved the recommended Cognia options on 2026-12-21.
- X-POLICY / X-SLO: all 11 owner questions accepted at draft defaults; tunable values live in one config (`service.toml` `[policy]`/`[slo]`); safety invariants remain fixed.
- NC1 scope cut (`nc-policy-config`): only the 5 actively consumed policy keys (`approval_ttl_max`, `wiki_cooldown`, `max_fanout`, `max_query_deadline_ms`, `disk_free_floor`) are wired as configurable in `service.toml` now; the other 31 keys remain documented as approved defaults, not yet configurable until a consumer reads them.
- Temporary pacing changes and their expiry are recorded in `private/PACE.md` (lead's PC only).
- X-REVIEWER (PROVISIONAL): peers may substitute for the named human reviewer for `K5` walkthrough and `X-GOLD`, subject to: (a) two independent cross-family labelers (`ag.deepthink`, `cx.deepthink`) with no authorship of the evaluated code, (b) a fresh-session adjudicator with no labeling context, (c) owner 5% spot-check (~23/460 cases) before `X-GOLD` freeze, (d) results marked `peer-adjudicated`. Human re-check stays in `X-RELEASE-REVIEW` at post-MVP G4.
- Browser walkthrough: one consolidated 30-min owner manual browser walkthrough scheduled after the `NL1` live suite passes on host GPU0 (profile final).

## GitHub default branch (OWNER DECISION, 2026-12-23)

- `dev` is the default branch on GitHub, so that a clone opens the current state. `main` stays unchanged until a release; since 2026-12-26 a release needs passed checks, not a separate approval (last section).

## Plan & flow audit D1–D8 (OWNER DECISION, 2026-12-21)

The owner adopted `PLAN-AUDIT.md` (LOW-ROI table) and `FLOW-AUDIT.md` from the December 21 audit. `PLAN_DETAILED.md` was updated (backup `PLAN_DETAILED.pre1221.md`). These historical sources are outside the clone.
- **D1** (done): dropped parked lanes `imp12-path-citation`, `nx-duration`, `nx-or` (+ `NX5`/`NX5b`/`S1` regex patches); archived in `_pkg/archive/dropped-lanes-1221.bundle`. Low-ROI `ND2` (`nd-portable-followup`) stopped.
- **D2**: folded `I3` (`storage/equivalence`) into `I2` (`storage/reindex`) as 2 differential tests (`test_mfx39_sets`, `test_mfx39_query`); engineering WP denominator `67 -> 66`.
- **D3**: reduced `V2` benchmark matrix from 384 Cartesian cells to 16 targeted corner cells (≥3 repeats × ~200 queries).
- **D4**: dropped `G1` historical red-log audit (`test_g1_red`) and duplicate `B_*` browser passes (5 redundant passes dropped: `U1` 5→1 consolidated walkthrough, `G2a` `B_g2_journey` dropped).
- **D5**: deferred `G2b`, `G3`, `G4a`, `G4b` to `DEFERRED(post-MVP)` (active MVP WPs `72 -> 67`: 66 engineering + `G2a`). Solo MVP quality check uses frozen 40-case `docs/labels/x-labels-starter-v1.md`; solo owner authorizes `main` merge directly after MVP-C + lean `G1`/`G2a`.
- **D6**: decoupled `K5` technical completion from human `X-REVIEWER` (peer substitute / simulated distinct actor IDs).
- **D7** (stopped 2026-12-23, see "External canon"; value only for a second authority): replace the `src/cognia/compiler/atoms.py` English regex parser with structural + grounding checks (schema, span/byte-anchor bounds, enum consistency, numeric/exception cue presence).
- **D8** (scan done 2026-12-23, `7aa49b6`: 3,000 rows in 34 ms; the authorized-set cache is deferred, it would save about 3 ms of a 125 ms query): vectorize `src/cognia/retrieval/exact_dense.py` with `numpy` matmul (`numpy` runtime dependency approved) and cache `src/cognia/retrieval/hybrid.py` authorized unit sets + digests per `policy_epoch`.

## ND1 rebuild inputs (LEAD DECISION, 2026-12-21)

- `moves` are rebuild inputs: a shadow rebuild resumes only on identical inputs (digest), otherwise it starts fresh; the `STALE_CHECKPOINT` guard stays. Follow-up: vector reuse across revisions on moves.

## External canon: Cognia reads and proposes (OWNER DECISION, 2026-12-23)

- An external knowledge canon stays the only authority for the user's knowledge. Cognia reads a versioned snapshot of it and may propose changes; it never writes to the canon and holds no second authority.
- Stopped under this decision (value only for the lab or for a second authority): K5, I2a, I2, V1, V2 and the D7 atom checks. U1a read handlers, U1 read surfaces and G1 keep their value without the I2 dependency.
- The first integration is synthetic. The snapshot reader (wave 1231, merged `828c27e`, gold set `cb1e104`, synthetic snapshots only) must refuse a snapshot that is not marked synthetic. Reading real canon files and any operational integration need a separate owner decision after the pilot result.
- The canon owns document classes and the allowlist. Cognia enforces them and fails closed: no class means withheld.

## Audit 1222: fixes and accepted gaps (LEAD DECISION, 2026-12-23)

- Fixed so far (waves 1226 and 1227): a repeated capture that failed after the lease time, a comparison that hung on low memory, an installer that read a wrong scope field, a zero lease time, and slow dense search (D8).
- Accepted gap: the A5 deny filter is not applied on the read path. No deny ledger is configured today, so nothing is exposed. It must be fixed before a deny ledger is configured.

## Korean search and damaged sources (LEAD DECISION, 2026-12-23)

The owner's standing order to take the recommended option covers the two questions below.

- Korean words match by two-syllable pairs inside each word, so a noun is found with a particle attached (`검색` finds `검색은`). Query parts of three or more syllables also match across spaces (`한국어검색` finds `한국어 검색`). Latin words and numbers match exactly. A query with several words needs all of them, in any order. Whole-word hits rank first.
- Sources published before this change keep their old index and stay searchable. A search that uses one returns status OK with a `CHANNEL_UNAVAILABLE` warning, because its word matching differs. The alternative, treating them as missing, would have made every existing store PARTIAL.
- Search has no page cursor across calls: `next_cursor` stays null, `RESULT_TRUNCATED` says there is more, and `--top-k` goes up to 100. D8 is unchanged.
- A damaged source no longer hides behind an empty result: evidence search reports PARTIAL and names it as `evidence:source:<id>`. A source the caller may not see is never named.

## A new request starts a fresh retry round (LEAD DECISION, 2026-12-23)

The owner's standing order to take the recommended option covers the questions below. Design: wave 1232, D1 to D3.

- Attempt round = one request (owner epoch). A new user request that meets an unfinished task starts a fresh round: attempts go back to zero and the new request's own deadline applies. Inside one request the deadline and the limit of three attempts do not change. The fence still only goes up. The alternative, keeping the failure for good, meant that content whose publish failed once could not be published again. IMP-8 is not reopened.
- Cognia measures free RAM, disk and GPU memory again before a job when no job holds any, so "free memory, then try again" works without a restart. Totals and the GPU list stay as first measured, so one slow `nvidia-smi` cannot make a GPU job impossible. A reject for free RAM, free GPU memory or free disk is retryable.
- `cognia kb reindex` rebuilds the search index of local sources that were captured before the Korean search change. The old-index warning names it. Sources it cannot read again are reported as skipped.
- Publications of a source are ordered by when they were published, per source, not by event number. An older revision that finishes late is recorded as `superseded` and never replaces a newer one.

## Approved recommendations (OWNER DECISION, 2026-12-23)

- Canon writing stays outside Cognia: the requirements R08 and C17 to C22 are STOPPED under the external-canon decision. The code that exists stays; no new work starts on them.
- The real knowledge base is not connected, and real private documents are not added (M-O03), until the one measurement of the meaning search is done and reported. NOT APPROVED until then, and the report alone approves nothing. After that it still needs its own approval by the owner, which names the allowed document classes, the backup place and the way to withdraw a document.
- Wave-1231 lanes N and C and item C3 remain on hold pending separate approval for local-model access to real documents.
- Working files in `_pkg/briefs` that are older than 7 days and that no current text names go into a checked archive and are then removed. `_pkg/downloads` stays, except unpacked copies whose archive is kept there (owner, 2026-12-27: delete what the workspace does not use).

## Search by meaning: what a vector covers (lead, 2026-12-23; measured)

- `multilingual-e5-small` makes one 384-value vector per non-blank line, on CPU, offline and opt-in. `near3-v1` keeps the centre line and tries the nearest non-blank line before it, then the one after it; each is added only if the total stays at or below 600 characters, joining line feeds not counted. The citation stays on the centre line. The cosine floor is 0.82. Word and meaning hits are joined by reciprocal-rank fusion with k=60 and equal weights.
- Misses on the open practice set (97 expected places), question alone / up to five search terms plus the question: words only 37 / 15, one-line vectors 24 / 22, vectors with neighbours 21 / 12. Fusion was simulated. Repeat it on the built code, then freeze the commit, script and settings before the one report-only run on the sealed set. Keep the sealed questions, corpus and totals out of tuning.

## Approved recommendations (OWNER DECISION, 2026-12-25)

The owner approved the lead's recommendations for the open decisions ("go with all recommendations").

- Sealed-run aggregate figures are not published.
- The real knowledge base is read only through a snapshot export. This sets the access path; a real read still needs its own approval before it starts. Open export points: `docs/BACKLOG.md` section G.
- A torch upgrade is its own lane with a GPU test.
- Next search step: measure the 1,000-file common-word search on an idle PC first (`docs/BACKLOG.md` 44), then decide on speed work. Superseded the same day; see the next section.
- Install, upgrade and external-drive checks run once before a release. The external-drive check was reduced on 2026-12-30: see "First release".
- The session guard hook source is part of the public lead copy once two reviewers pass its privacy check.

## Approved recommendations, second set (OWNER DECISION, 2026-12-25)

The owner approved the lead's recommendations for five further questions ("go with the recommendation for all").

- The separate idle-PC measurement of the common-word search is dropped. The CPU time at 1,000 files (3.08 s and 3.81 s, `docs/MEASUREMENTS.md` 2.1) already misses the 1 s target, so the run could not change the decision. The speed work starts from a CPU profile on a reused corpus (`ops/lead/plan/search-speed/`).
- No lane is opened only to record state (`docs/WORKING-INSTRUCTIONS.md`, "Efficient delivery").
- A lane whose changes are documents only needs one reviewer and no full test suite; link, copy and whitespace checks run instead. The file of test durations stays out of such lanes. The root `README.md` is the exception: tests run its command blocks, so a lane that changes it runs the full suite (lead decision of 2026-12-25 under this approval).
- The plugin marketplace that lives outside this configuration folder is not added again and not removed (removing could delete a folder of another configuration; no plugin is installed from it); the environment check no longer reports it.
- Commits and pull requests of this public repository carry no session link line; the `Co-Authored-By` line stays. Pushed history is not rewritten.

## KURE-v3 practice trial deferred, e5-small stays (LEAD DECISION, 2026-12-26)

The KURE-v3 question was put to the owner on 2026-12-26 and received no answer. The owner then directed the lead to continue with the open items as recorded. The owner’s standing order to take the recommended option covers this decision.

Defer the KURE-v3 download and trial. Keep `e5-small` for meaning search. The item is closed.

- With `e5-small` on the open practice set, the built-product run missed 22 of 97 expected places using the question alone. The earlier fusion simulation missed 21 of 97 with the question alone and 12 of 97 with search terms plus the question. [Measurements, section 1.1](MEASUREMENTS.md#11-meaning-search-on-the-open-practice-set-near3-v1-selection)
- The KURE-v3 records give no publisher, immutable revision, size or licence. Package and model downloads remain on hold pending owner approval. [Measurements, section 8](MEASUREMENTS.md#8-not-measured-yet)
- A model swap requires its own pinned model files and a full re-embedding of the in-scope sources. The embedder verifies the installed pin, and existing vectors belong to the fingerprint of the previous model. See `src/cognia/application/wiring.py:177–224`, `src/cognia/retrieval/semantic.py:19–30` and `src/cognia/application/evidence.py:371–413`.

Reopen only at the owner’s request. Before any trial step, obtain the owner’s approval of the model source, immutable revision, files, size and licence, and a plan score of at least 91/100. Use only the open practice set. The sealed set is excluded.

## Push, merge to main and release without asking (OWNER DECISION, 2026-12-26)

The owner allowed the lead to push, merge to `main` and release in `greatgc-flow/cognia` without asking each time, once the checks have passed. Reason: the approval step added waiting and no check. Unchanged: no force push, nothing private in public text, no real knowledge-base data, and any other transfer outside the lead PC needs the owner's own approval. This decision overrides the older "never merge main without approval" text in the design package, which stays as written.

## Working defaults on the lead PC (OWNER DECISION, 2026-12-26)

- Claude Code subagents run on Sonnet unless a call names another model, to spread quota use. Effective selection was still NOT_RUN as of 2027-01-01.
- Without an answer from the owner, the lead takes the recommended option and goes on, except where a rule requires the owner's yes.

## Updates at a clean-up (OWNER DECISION, 2026-12-27)

At a clean-up the lead updates dependency packages and tools to their latest versions at once and deals with a fault when it shows. A pin with a written reason stays, and a tool that shares a store or an environment with running sessions waits until they are idle. This replaces the separate yes per version of 2026-12-26 for Claude Code, Codex, Git and PeerHub.

## Hermes link and release checks (OWNER DECISION, 2026-12-28)

- **What Hermes may read later:** entries of the external knowledge base graded general, internal and personal; read-only, by a local model on the lead PC only. Sensitive entries stay out for now, ungraded ones are withheld, stored keys and credentials are never entries. This is the answer to the open point of the decision below.
- **Only planning is approved.** The first real export and the first real connection each need their own yes, asked after everything has been proven with invented text. The knowledge-base side writes the exporter, Cognia keeps the reader. The link stays out of the first release. Who writes the exporter changed on 2026-12-30: see "Exporter split and decisions store".
- **Release checks:** packages may be downloaded from PyPI into throwaway test environments for the install and upgrade checks. The owner attaches a USB drive for the external-drive check when asked. The USB drive was replaced on 2026-12-30: see "First release".
- Licence and version of the first release are decided together with its scope, after the checks. Decided on 2026-12-30: see "First release".

## After the Hermes trial (OWNER DECISION, 2026-12-27)

The owner took every recommendation of the report on the trial:

- The first release leaves the Hermes link out. Its scope is fixed after the install, upgrade and external-drive checks.
- Hermes is not linked to a real knowledge base yet. First the repeat for H2 with a stop rule ([requests](requests.md), 5a) must pass; then the link is read-only and covers only entries the owner has approved for this recipient. The owner names those entries then.
- The PyPI name is chosen when publishing is planned.
- On the lead PC new lead sessions start on Opus, and a bare `git stash` and stopping programs by name are denied in the user settings. The automatic clear of a resting session was left out at first; on 2026-12-28 the owner approved its use, only after a mark that the lead sets at a clean stopping point.

## Newer-format ledgers: accepted gap (LEAD DECISION, 2026-12-30)

- If a `-wal` exists and its `-shm` is missing, a read through the normal connection of an older program can create a new `-shm`. It is an index without user data; ledger and `-wal` stay identical, and the early check and the publisher refusal create none. Avoiding it for reads would lock out other readers.

## Exporter split and decisions store (OWNER DECISION, 2026-12-30)

- **Exporter (R6, Q9 of its plan):** the owner's answer in substance: build it in-house as far as possible; share the work with the knowledge-base side only where it is needed.
- **The lead's reading** of that answer: Cognia builds the general tool, the format, the audit and the checks with invented data, in this repository, as the next slices of step 9 (`_pkg/plan/hermes-export/PLAN.md`). Only what needs the real knowledge base (grade rules, the run over real entries, keeping the decisions outside the checkout) is shared with the knowledge-base side. Real knowledge-base content is never ours. The knowledge-base side has asked the owner to confirm this split in its own channel; until then it does paper work only, which does not hold up our slices.
- **Decisions store (Q-E1, yes):** it gets a backup of its own; after a restore, exports stay blocked until a person confirms the last export number.
- **Withdrawal (Q-E2, yes):** the knowledge-base side may withdraw an entry at any time without asking; making a withdrawn or sensitive entry eligible again needs the owner.
- **Grade changes (Q-E3, yes):** moving an entry to a less strict grade always needs the owner's own yes.
- **Live run (Q10, yes):** it is planned in Windows Sandbox with invented text, as its own small slice. Nothing live before that.
- A run over real entries, serving them and connecting the real base each still need their own yes. Any future real export also requires HE7R and a separate design. See [Checkout-only first publication](#checkout-only-first-publication).

## First release (OWNER DECISION, 2026-12-30)

Answers to R3 and R2 of [requests](requests.md); options in `_pkg/plan/release-1/PROPOSAL.md`, section 2.

- **Licence (R3.1):** MIT, holder `greatgc-flow`.
- **Version (R3.2):** 0.1.0, tag `v0.1.0`.
- **Scope (R3.3):** the release supports only the Windows knowledge-base functions. Meaning search, the local lab and model download are experimental. The initial Hermes link exclusion was refined in the [closing decisions](#first-release-closing-decisions).
- **Channel (R3.4):** GitHub release only; no PyPI now.
- **Meaning of "release" (R3.5):** tag, notes and source archive, marked pre-release.
- **External-drive check (R3.6 reduced, R2 dropped):** no USB drive. A short scripted check on a cloud-synced virtual drive of the lead PC, with invented data only, removed afterwards. The notes then list unplugging, replugging, a change of the drive letter and NTFS as not checked. If that drive does not fit, the check is left out and named as not done.

## Work gates and shared-PC slots (OWNER REQUEST, 2026-12-30)

- Write and independently score requirements, analysis, design and plan at 91 or above before test-first work. Stop a unit when a precondition changes materially.
- Bundle work needing the shared PC lock into booked slots; record at boundaries, not for every small edit.
- At today's measured rate, including rework: about 208 net minutes to verified release, 467 to the invented-data exporter, 572 to local close; without new rework: 173, 365 and 441.
- Source: `_pkg/plan/program-1230/REVIEW.md` (Decision column) and `PROGRAMME.md` (gates); independent score 99.

## Lead tools and checks (LEAD DECISION, 2026-12-28)

- The tool update comes before the clean-up (owner's order). Fixes to lead tools drop a new feature that costs review rounds instead of repairing it (reuse of old approvals was removed). The runner leaves the external drive out, because that part failed two reviews and needs the owner's drive anyway (the drive check was reduced on 2026-12-30: see "First release"). The path check became lexical, because every link is refused per component before it and `resolve()` is unreliable while files change.

## First release, closing decisions

Owner decision, 2026-12-30.

- After two privacy reviews, take a new candidate from the tip of `dev` after the archive cleanup. It includes the Hermes link selection slice in source. The wheel excludes the Hermes link.
- Exclude `ops/` from the source archive and keep it in the tagged repository. Keep the name “Hermes link.” Use neutral merge subjects going forward and preserve history.
- Publish today. The release can omit the drive check with a plain sentence. Leave internal review status out of the release text and README opening.
- Across public material, exclude private or personal names, addresses, account figures, host or user paths, drive letters, machine names and real knowledge-base content.
- Exclude work-step labels from release text, README, tag and title. Source comments and test names follow repository conventions, with a single post-release cleanup. [Backlog](BACKLOG.md#i-first-release-follow-ups-2026-12-30).

## Release method fixes

Owner decision, 2026-12-30 afternoon. See [Review and evidence by change class](#review-and-evidence-by-change-class) for the later review rules.

1. Add an executable public-text check to the test suite with an explicit scope list. Use one final privacy reader.
2. Put acceptance criteria in the plan before work. Judge against them. Outside those criteria, apply the realistic single-fault rule below and record other findings as follow-ups.
3. Run first and review after. Put publication commands in scripts with a dry mode. Run a tool for a real environment there once on its first day.
4. Reuse install and upgrade receipts on a later candidate when all files on the install path are unchanged. Always run the full suite on the candidate.
5. Run startup rehearsals inside the shared lock or with limits that are independent of load.
6. Keep every existing assertion unless a ruling names one to remove. Use one review seat for a one-file test or document delta after approval. Verify claims about tool behavior by running the command before a fix round. Gate privacy and archive scope before freezing a candidate. Give a low-return release-day gate a prepared omission path and at most one fix round.

Repeated reading stood in for execution against written criteria. Evidence tied to one commit made each late finding restart the chain. On release day that cost three review rounds for three files, four asks for publication commands and three fix rounds for a tool that failed on its first real run.

## Checkout-only first publication

Owner-approved split, 2026-12-31. From a source checkout run `python -m cognia.cli.hermes_link_export`. The shipped `cognia` CLI leaves the command out because the wheel excludes all `hermes_link*` modules.
- HE7 published invented data to a new folder only. Since HE7R a newer export takes the place of the published folder.
- `--withdraw` takes an entry out of service and records it. `--repair` reconciles the store, marker and journal. The exporter sets aside a folder that may serve a withdrawn entry even when the run refuses.
- HE7R takes replacement, withdrawal, retirement and recovery. The earlier attempt took 14 fix rounds with requirements but no state design. Start HE7R with a scored state design.
- A run over real entries requires HE7R, its own design and direct owner approval.

## What a refused run saw (LEAD DECISION, 2026-12-31)

What a refused run saw withdrawn is kept until the store records it or a repair carries it. While the store history neither withdraws such an entry nor reinstates it, the store and marker are refused as `RESTORE_UNCONFIRMED` and `--repair` is the way out.

## Review and evidence by change class

Method decisions, 2026-12-30.
- Private one-shot tools require a real run and tests. Documents and product slices take one seat, with two at product assembly. Safety, data loss and release output take two seats.
- A reviewer is a different model or a separate agent that did not author the material. The same provider may supply the reviewers.
- After two rounds with new findings of one class, stop patching and write a state design. A finding outside acceptance blocks only for a realistic single fault.
- Before coding a slice with durable state, write its state table. When a lane touches a shipped module, include the full suite's repository guards in its first focused run.
- Record per-stage updates in HANDOFF and DECISIONS only. Record measurements at a release or milestone.

## Replacing and withdrawing a published export (LEAD DECISION, 2026-12-31)

State design for HE7R: replacement, withdrawal, retirement and recovery of an export that is already published. Built and merged on 2026-12-31 (`f821648`). On 2026-12-30, HE4 name audit (`10875a3`), HE5 citation audit (`ca07a62`) and HE3 decisions store (`1adc208`) merged. On 2026-12-31, HE6A repeated audits and withholding to stability, HE6B bound the audit report and handoff, and HE7 ran all 11 first-publication fault controls. Those three landed together. Both reviewers approved the assembled tip, completing X1. It applies the decisions-store answer in [Exporter split and decisions store](#exporter-split-and-decisions-store-owner-decision-2026-12-30) and follows [Checkout-only first publication](#checkout-only-first-publication).

Why: the earlier attempt had requirements but no state design and took 14 fix rounds. The states, refusals and recovery steps are now written down first and checked by a small model over invented data.

- **State:** the served folder, the decision history with its marker (written marker first, then store), a journal beside the served folder, and a folder for retired exports. The journal keeps the last accepted history, what that history had withdrawn, what a refused run saw withdrawn, and withdrawals not yet recorded.
- **Commands:** publish or replace with a higher export number; `--withdraw`; one `--repair` that names the marker's export number and policy revision and the digest of the store history.
- **Restore rule:** after a store restore nothing is written until a person confirms those two numbers. A confirmation cannot be used a second time, and numbers never go down.
- **Withdrawal:** an entry is recorded as withdrawn only once the served folder can no longer give it. A retired export never returns to the served name.
- **Order:** retirement of withdrawn entries runs before the restore refusal. A refused run may therefore move the served folder aside and update its journal, but writes no export, store or marker.
- **Repair:** one history event states the policy revision that it reaches, always above every number known, so a repair never depends on how far behind the store is. No instruction lets an older marker replace one that can be read. After every repair the output asks for the withdrawals that neither the store nor the journal knows.
- **Delivery:** slices that merge alone: lock; journal and refusal codes; replacement; retirement; `--repair`; `--withdraw`.

Rejected alternatives:

- Write the store first and let a marker that is behind catch up: an older store could then pass unnoticed.
- Retire only after all checks pass: a withdrawn entry would stay served while a restore or journal problem is open.
- Also check the history checkpoint: not adopted.
- Combine withdrawal with publishing: withdrawal would then depend on a build and its sources.
- Several repair commands: one command with one confirmation covers the cases.
- Treat a missing journal as a new publication whenever it is absent: an older history could be published again.
- Retire an export for other reasons, such as a stricter grade: only withdrawal retires.
- Keep the store and marker paths in the journal: not adopted.
- Give a lost marker with no copy a command way out: it stays refused.
- Patch the earlier recovery code: the recovery part is rewritten; only small parts are reused.

Accepted limits:

- There is no interlock with readers: a folder stays served until a run retires it, and open sessions or hand copies keep the text.
- A withdrawal made directly in the decision store takes effect on the export at the next run.
- If a store restore also replaces the marker, only the journal's memory protects. If the journal and the served folder are put back too, a withdrawn entry is published again (seen in the [HE8 trial](MEASUREMENTS.md#invented-replacement-withdrawal-and-restore-trial-2026-12-31)).
- A marker lost with no copy has no way out by command.
- A store write that is cut or refused needs a person to run the repair.
- A withdrawal request is lost if the journal is lost before the decision store records it, or if the journal and the retired folder are both lost before anything was published.
- A repair loses decisions that the named history lacks. It can apply again a withdrawal whose later reinstatement it cannot see, or carry one that was seen only in a store later discarded. Both only tighten.
- After a cut or refused repair, pending withdrawals are written to the decision store found by the next run that passes the checks.
- File locks do not stop hand edits. Power loss is not tested.
- After an entry's grade makes it no longer eligible, a failed build leaves the old export serving it.
- Publications made before this work are refused as missing a journal; `--repair` accepts them.
- A build from before this work reads a repaired store as damaged.

## Backlog 133, closed without a change (2027-01-01)

Owner decision. The public-text scan also reports an allowed file URI that holds an encoded path separator. This refuses too much and lets nothing through. A tried fix added about 50 lines to the privacy scan and loosened it. If the refusal ever blocks real text, judge the allowance on the decoded address and keep the written form for the report.

## Lead harness, owner decisions of 2027-01-01

- The environment check and the temp sweep run at session start and after a clear, not after a compaction or a resume: they repeated the same work in a running session.
- Package installs (`npm ci`), closing issues and removing worktrees are no longer allowed user-wide without a check. Pushes and peer asks stay allowed, every lead needs them.
- The local model test bed beside the repository stays complete.
- Reports to the owner are one line. Peer, model and effort follow the live quota; no fixed one.
