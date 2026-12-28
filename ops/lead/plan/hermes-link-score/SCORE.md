VERDICT: changes
SCORE: 81/100

## Findings (ordered by weight)

### 1. Runtime "local only" enforcement and Hermes gateway containment are underspecified (Blocking: yes, -6)
- **Place:** `DESIGN.md` ("Locked Windows profile", "Replacement and proof" #1), `PLAN.md` (Lane 3).
- **Reason:** `DESIGN.md` states *"Keep network adapters and tunnels unavailable to the slot, allow only the expected loopback endpoints and block network restoration until linked processes exit"* and *"Check the isolation state and effective profile at startup and while serving"*, but specifies no concrete Windows enforcement mechanism for either. Disabling NICs does not prevent re-enablement, and "block network restoration" is not a built-in Job Object feature. It also omits (a) who performs the "while serving" check and on what trigger (the MCP server only runs during `kb_search`/`kb_read`, not during LLM generation or idle gaps), (b) read-only ACL protection on the supervisor-owned `HERMES_HOME` config so neither Hermes nor an accidental edit can mutate settings mid-run, and (c) containment of the persistent Hermes gateway daemon documented in `hermes-trial/STEP4.md:33` (which stays alive for an hour across one-shot calls unless bound inside a non-breakable Windows Job Object). In `PLAN.md` Lane 3, "config drift" is only a two-word bullet with no explicit test that mutates a setting or network state *while Hermes is running*.
- **Fix:** Specify a concrete Windows OS isolation control bound to the dedicated local execution identity or AppContainer (e.g., Windows Firewall outbound-deny rule for all non-loopback traffic, allowing only the approved `127.0.0.1` model port, which holds even if an adapter is toggled). Make the supervisor-owned `HERMES_HOME` config read-only to the linked identity. Define a supervisor watchdog plus pre-tool-call re-verification (control record, config digest, listener PID/bind, isolation rule) that kills the Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, without `BREAKAWAY_OK`) on any drift, explicitly covering the Hermes gateway process. Add a Lane 3/4 test that changes config and network state *mid-session* and proves fail-closed termination before any further text or egress.

### 2. Contradictory Windows paging requirement vs. local-model commit headroom (Blocking: yes, -4)
- **Place:** `ANALYSIS.md` ("Copies and removal"), `DESIGN.md` ("Locked Windows profile"), `REQUIREMENTS.md` (R7), `PLAN.md` ("PC slots").
- **Reason:** `DESIGN.md` makes *"Verify host paging/hibernation and crash reporting cannot retain linked data outside that boundary... If the host cannot meet these checks, it is ineligible"* a hard launch blocker. Yet `PLAN.md` ("PC slots") relies on Windows commit headroom (`24 GiB free-commit start target and 4 GiB floor`), which on a Windows workstation requires `pagefile.sys` to be active. Under the realistic threat model (mistakes, stale copies, wrong profile, prompt injection — no exotic forensics), requiring proof that `pagefile.sys` cannot retain linked data without naming a realizable Windows control makes host qualification either unpassable or silently weakened at Lane 3.
- **Fix:** Separate realistic containment (hibernation off, WER local crash dumps off or contained, Windows Search indexing excluded, clipboard history off, VSS/System Restore excluded on the disposable volume) from raw pagefile forensics. Either specify a concrete Windows setting that satisfies it (e.g., encrypted paging via `fsutil behavior set encryptpagingfile 1` or `ClearPageFileAtShutdown`) or explicitly classify raw `pagefile.sys` forensics as out of scope for the realistic threat model and remove the unachievable blocker.

### 3. `parse_spans` / `LexicalIndex` reuse glosses over blank lines (`start == end`) and port requirements (Blocking: no, -3)
- **Place:** `ANALYSIS.md` ("Search path"), `DESIGN.md` ("Two tools"), `PLAN.md` (Lane 2).
- **Reason:** `DESIGN.md` says *"Adapt the existing span parser to admitted entry bytes and keep the reader's exported line numbering."* In code, `canon_snapshot.line_spans` (`src/cognia/retrieval/canon_snapshot.py:249-260`) emits `(start, end)` with `start == end` for blank lines, whereas `parse_spans` (`src/cognia/compiler/spans.py:48,83`) rejects `start == end` with `InvalidSpanRequest` (`0 <= start < end <= size`) and requires `AuthorityPort` and `RawStorePort`, while `make_anchor` (`src/cognia/domain/anchors.py:42-50`) requires `RefV1` with `kind == "source_version"`. Passing `line_spans` directly to `parse_spans` will fail on any entry with a blank line.
- **Fix:** State in `DESIGN.md` that the snapshot indexer skips empty lines (`start == end`) when building spans for `LexicalIndex` while preserving the original 1-based line numbers from `line_spans` in `unit_id`/metadata for citations and `kb_read`, and constructs `SpanBatch` directly (or through an in-memory stub) without disk-backed `AuthorityPort`/`RawStorePort`. Include a blank-line + CRLF entry in Lane 2's fixture.

### 4. Prompt-injection threat analysis and test focus on disabled tools rather than what remains possible with `kb_search` and `kb_read` (Blocking: no, -3)
- **Place:** `REQUIREMENTS.md` (R8), `DESIGN.md` ("Locked Windows profile"), `PLAN.md` (Lane 4).
- **Reason:** `REQUIREMENTS.md` R8 tests *"invented entries asking Hermes to send, write or run something"*, which is already structurally impossible because file, shell, web, and channel tools are disabled. The realistic worst-case risks that remain with `kb_search` and `kb_read` active are: (a) an instruction in an entry (especially a `core_rules` entry) hijacking the answer or forging a citation, (b) burning the 3-search budget to induce a false `NOT FOUND`, (c) pivoting to pull other *admitted* entries (e.g., personal entries) into the local reply, or (d) emitting raw terminal control/ANSI escape sequences. `DESIGN.md` does not state this residual risk, and Lane 4 has only one generic injection case.
- **Fix:** State the residual risk for the two-tool surface in `DESIGN.md` (no exfiltration or external side effects, but possible answer hijack, forged citation, budget exhaustion, or cross-entry quoting within the admitted snapshot; sanitize non-printable control characters before console display). Expand Lane 4's invented injection check to test an answer-override / fake-citation / budget-burn instruction inside a `core_rules` or `content` entry.

### 5. Missing red-before-green causes and negative controls for security probes (Blocking: no, -2)
- **Place:** `PLAN.md` ("Ordered lanes").
- **Reason:** `PLAN.md` lists exit checks for Lanes 1–4 but does not specify failing-first (red) causes or negative controls proving the security probes can fail. For example, an egress check that only runs inside the isolated slot without first proving the same probe succeeds before isolation, or a write-observer without a planted outside-root write that it catches, can pass vacuously.
- **Fix:** Add explicit red-cause and negative-control requirements per lane in `PLAN.md`: egress probe succeeds without isolation and fails with it; write/purge observer detects a planted outside-root file; `load_snapshot` remains red with `NOT_SYNTHETIC` on `synthetic: false` while only the dedicated link admits the bound candidate.

### 6. Per-lane owned modules/paths are not named (Blocking: no, -1)
- **Place:** `PLAN.md` ("Ordered lanes").
- **Reason:** Lanes 0–4 describe behavior without naming target modules or directories, making parallel ownership and Cognia layer boundaries (`retrieval/` vs. `application/` vs. `mcp/`) implicit.
- **Fix:** Add target paths per lane in `PLAN.md` (external-KB exporter in Lane 1; `retrieval/` shared parser helper + `application/` snapshot link use case + `mcp/` stdio surface in Lane 2; isolated launcher/profile tooling in Lane 3).

---

## Code-fact verification (Criterion 2)

All 12 claims below were verified directly in `{{REPOSITORY}}`. (Note: `.git/HEAD` was denied by tool policy, so the `1188968` commit hash itself could not be independently verified from `.git`; all `file:line` claims were verified against the current checkout.)

| # | Plan claim | Verified location | Result |
|---|---|---|---|
| 1 | `load_snapshot` refuses `synthetic: false` (`NOT_SYNTHETIC`) | `src/cognia/retrieval/canon_snapshot.py:341,357-358` | Confirmed (`if head["synthetic"] is not True: raise SnapshotRefused("NOT_SYNTHETIC", ...)`). |
| 2 | Allowlist recipient check (`cloud` default, `local` refused under `cloud`) | `src/cognia/retrieval/canon_snapshot.py:170,192-193` | Confirmed. |
| 3 | Body SHA-256, record count, entry filtering into `entries`/`hidden`, and `resolve` | `src/cognia/retrieval/canon_snapshot.py:365-404,556` | Confirmed. |
| 4 | `check_evidence` checks supplied report and commit, not repository of origin | `src/cognia/retrieval/canon_snapshot.py:630-644` | Confirmed. |
| 5 | `canon_bundle.py` is absent from this checkout | `src/cognia/retrieval/canon_bundle.py` | Confirmed (file does not exist; Wave 1231 `DESIGN.md:212` has the design). |
| 6 | Folder ingest reads raw bytes and stores them in `capture.sqlite` under the import root | `src/cognia/application/ingest.py:143,158,178` | Confirmed (`docs/BACKLOG.md:125` confirms missing grade filter). |
| 7 | `LexicalIndex` stages and ranks text with SQLite FTS5 | `src/cognia/retrieval/lexical.py:200,230,272` | Confirmed (see Finding 3 on `SpanBatch` / blank-line mismatch). |
| 8 | `parse_spans` accepts a span parser callable | `src/cognia/compiler/spans.py:83` | Confirmed (see Finding 3 on `start < end` and `AuthorityPort`/`RawStorePort`). |
| 9 | MCP stdio allowlisted tool pattern around `Facade`; `evidence.py` emits span `target` | `src/cognia/mcp/stdio.py:298,324,376`; `src/cognia/application/evidence.py:683` | Confirmed (`docs/BACKLOG.md:54` item 92 confirmed). |
| 10 | Publication WAL store, `unpublish_source` keeps capture/files, `_stage` writes lexical FTS | `src/cognia/storage/publish.py:1003,1183,1241` | Confirmed (`:832` is an FTS verification query inside `_verify_candidate`). |
| 11 | Semantic sidecars store float32 vectors in SQLite and read FTS text | `src/cognia/storage/publish.py:2171,2206,2230`; `src/cognia/storage/semantic_store.py:15,22,94,104` | Confirmed. |
| 12 | Erasure, dependency lineage, backup/restore deny replay, and decisions | `src/cognia/storage/erasure.py:64,158,203,218`; `storage/dependencies.py:81`; `storage/backup.py:32,90`; `application/kb_backup.py:389,515`; `docs/DECISIONS.md:188,218,230,276` | Confirmed. |

---

## Summary across the 8 criteria

1. **Purpose:** Right scope and minimal surface. Properly leaves Wave 1231 lanes N/C/C2/C3, bundles, notes, embeddings, and folder ingest out; exposes only `kb_search` and `kb_read`.
2. **Facts:** Strong — 12/12 sampled code claims verified accurately, with one implementation mismatch around `parse_spans` + blank lines (Finding 3).
3. **Leaks and leftovers:** Good coverage of snapshot, SQLite/FTS, vectors, caches, Hermes state, logs, and backups; monotonic export floor and restore-independent control record prevent a withdrawn entry from returning. One contradiction on Windows `pagefile.sys` vs. commit headroom (Finding 2); also note CLI-arg query text could hit `PSReadLine` history unless passed via stdin/console prompt.
4. **"Local only":** Startup intent is sound, but runtime enforcement and mid-run drift detection/containment (including Windows firewall/identity isolation, config ACLs, and the persistent Hermes gateway) are underspecified (Finding 1).
5. **Gate:** Strong. No lane reads real text or opens the refusal before owner approval; the two-stage gate (separate export and connection decisions bound to exact audited digests) gives the owner sufficient facts.
6. **Prompt injection:** Good structural isolation (two read-only tools only), but residual risks and Lane 4 testing need to target answer hijacking, fake citations, budget exhaustion, and `core_rules`-role text rather than already-disabled write/shell tools (Finding 4).
7. **Economy:** Well-ordered parallel lanes (0 → 1∥2∥3 → 4 → gate), realistic 3½–6½ person-day and 45–90 min PC-slot estimates grounded in H2 repeat timings; needs explicit red-before-green/negative controls and per-lane owned paths (Findings 5, 6).
8. **Public repository fit:** Clean — no real knowledge-base names, no real KB figures (draft cross-reference counts omitted), no private host paths, consistent use of "external knowledge base".
