VERDICT: changes
SCORE: 84/100

# Independent Plan Check: Read-Only Hermes Link (Step 9, 2026-12-30 update)

Reviewed candidate: `{{PACKAGE}}/plan/hermes-link/` (`REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, `PLAN.md`, `STEP9-PREP.md`), preview blocks `{{PACKAGE}}/briefs/w9-HL0.block.txt`, `w9-HL2.block.txt`, `w9-HL3.block.txt`, and `w9-hermes-exporter.request.md`, against `{{REPOSITORY}}` (stated `dev` = `main` = `ba45bc7`).

## Per-item status

- Purpose and safety: PASS (invented-only until owner gate; no agent handles passwords, real data or admin steps; wheel exclusion pattern is sound with probe fix in F5)
- Requirements to design to plan: FAIL (R6 lifecycle/purge/lock/swap has no owning lane or red/green tests; HL4 has no red/green row; R7 host-setting checks missing from HL3 red/green)
- Plan against repository NOW: PASS WITH GAPS (9 of 10 drift corrections verified accurate; backlog 94 has zero file collision; one missed `canon_snapshot.py` discrepancy on exact-allowlist matching in F3)
- Lanes and blocks: FAIL (owned sets are disjoint across HL0/HL2/HL3/HL4; however Q4 and Q5 are absent from `DESIGN.md`/`PLAN.md`/blocks, and HL3 block retains stale "all four MCP checks" wording)
- Dependencies and early stop: PASS (STEP9-PREP section 3 table is accurate; earliest cheap stop is the two-probe firewall test on the linked account before HL3 code if Q3 is answered early)
- Elegance and cost: PASS (lean reuse of `canon_snapshot.py`, `LexicalIndex`, `_windows_job.py`; watch Q4 cold-index latency vs 10 s discovery deadline at 16 MiB in HL4)

## Findings

### F1 — High (blocking, integration-pending): R6 replacement, purge, lock and crash-recovery logic has no owning lane or red/green tests (-5)
- **Where:** `PLAN.md:40-96` (lanes HL0–HL4), `DESIGN.md:20-24` (Replacement and proof 1–2).
- **Impact:** `DESIGN.md` requires an operator-owned serialization lock, a session-active marker that forces crash recovery if uncleared, full workspace purge with absence verification, fresh staging on the same volume, and an atomic control-record swap without rollback. None of HL0, HL2, HL3, or HL4 owns code implementing these mechanisms or names red/green tests for them, and HL4 has no `Red, then green` row at all. HL4's rehearsal (`A → closed and purged → B`, interrupted update, launcher crash, locked file) cannot pass without this code.
- **Fix:** Assign a lifecycle module (e.g., `src/cognia/system/hermes_link/lifecycle.py` in HL3 or `src/cognia/application/hermes_link_lifecycle.py` in HL4) with explicit `Owned` paths and `Red, then green` tests covering: operator lock serialization, refusal on an uncleared session-active marker, purge + absence check, locked-file cleanup failure leaving the link closed, and interrupted atomic swap leaving the link closed without rollback. Add a `Red, then green` row to HL4 covering wiring, `hermes_link_main.py`, and the outside-root canary observer.

### F2 — Medium-High (blocking, evidence-gap): Lead decisions Q4 and Q5 are absent from `DESIGN.md`, `PLAN.md`, and the lane blocks; `PLAN.md` still conflicts with Q2 (-4)
- **Where:** `DESIGN.md:18,32`, `PLAN.md:36,40-66`, `w9-HL0.block.txt:15-26`, `w9-HL2.block.txt:15-27`.
- **Impact:** `lane_block.py` builds implementer briefs solely from `REQUIREMENTS.md`, `DESIGN.md`, and `PLAN.md` — writers do not see `STEP9-PREP.md`.
  1. **Q5 (16 MiB snapshot cap constant):** `DESIGN.md:18` defers the cap to rehearsal and `w9-HL0.block.txt` never names `16 MiB`, so an HL0 writer cannot freeze the agreed constant in `contract.py`.
  2. **Q4 (three-search limit per MCP session, one session per question):** `DESIGN.md:32` says "per request", not "per MCP session", so an HL2 writer has no specification of how the server counts searches.
  3. **Q2 (HL4 wiring/tests start with HL0 exports):** `PLAN.md:36` still says "Integrate in HL4 after all three pass", blocking HL4 on HL1.
- **Fix:** Update `DESIGN.md` and `PLAN.md` directly before dispatching HL0: (a) name the `16 MiB` snapshot cap constant in `DESIGN.md` Two tools and `PLAN.md` HL0; (b) state "one link session per question, three-search limit counted per MCP session" in `DESIGN.md` Answer handling and `PLAN.md` HL2; (c) split HL4 in `PLAN.md:36` into wiring/tests (after HL0, HL2, HL3 with HL0 stand-in exports) and final rehearsal (after HL1 exports and HL3 PC qualification).

### F3 — Medium (regression/contract gap): HL2 misses `canon_snapshot.py`'s non-exact allowlist behavior (-3)
- **Where:** `PLAN.md:62-66`, `w9-HL2.block.txt:25-26`, `DESIGN.md:7,10`, verified against `src/cognia/retrieval/canon_snapshot.py:387-394` and `tests/retrieval/test_canon_snapshot.py:310-316`.
- **Impact:** `DESIGN.md` requires the `local` allowlist to contain *exactly* the emitted readable IDs and to "refuse an unexpected entry or a mismatched allowlist." In `canon_snapshot.py` today, an entry missing from `allowlist.ids` is silently routed to `hidden[rid] = "not_allowed"` instead of refused, and an ID in `allowlist.ids` that is absent or withheld is silently accepted (`test_s6_allowlist_filters`). HL2's `Repository limits` warns about `recipient="any"` and schema `1.1`, but misses this third discrepancy, and `test_admission_refusals` does not name it.
- **Fix:** Add to HL2 `Repository limits` that `load_snapshot` does not require `set(entries) == allowlist.ids`, and require the link admission path to refuse both an entry absent from the allowlist and an allowlist ID missing from `entries` (or naming a withheld record), with both cases named in `test_admission_refusals`.

### F4 — Medium (evidence-gap / block accuracy): HL3 block has stale scope wording, omits R7 host-setting tests in `Red, then green`, and omits `cwd` in `_windows_job.py` (-2)
- **Where:** `PLAN.md:70-79`, `w9-HL3.block.txt:23-27`, verified against `src/cognia/lab/engines/_windows_job.py:130`.
- **Impact:**
  1. `PLAN.md:76` (`w9-HL3.block.txt:25`) still asks HL3 to test "all four MCP checks ... Require server exit without a result on failure." After finding 3.2, the 4th check (control record) and server exit belong to HL2, not HL3; this misleads an HL3 writer who does not own the MCP server.
  2. `PLAN.md:78` (`Red, then green`, item 4 Host) names only unsafe storage roots, extra tool, and inherited proxy — it omits fake-reader tests for R7/DESIGN Storage & Profile checks (hibernation off, crash dumps/reports off or contained, search indexing/sync/restore-point/backup exclusions, and profile ACL read-only/edit-denial).
  3. `_windows_job.py:130` hardcodes `lpCurrentDirectory` to `str(Path(argv[0]).parent)`. HL3's `Repository limits` only mentions Job and standard handles, so a launched `python.exe` child would run in Python's install directory unless `cwd` is parameterized.
- **Fix:** Update HL3 `Work and exit check` to specify the 3 guard-hook checks (profile digest, enabled firewall + rule, approved loopback listener) returning safe reason codes; add fake-reader tests for hibernation, crash dumps/reports, exclusions, and profile ACL denial to `test_hermes_link_host_checks.py` in `Red, then green`; add optional `cwd` (defaulting to `Path(argv[0]).parent`) to HL3's `_windows_job.py` requirement.

### F5 — Low (evidence-gap): HL0 wheel-exclusion test does not require probing a nested `hermes_link/` directory and `.ps1` file (-1)
- **Where:** `PLAN.md:47`, `w9-HL0.block.txt:24`, `pyproject.toml:35-36`.
- **Impact:** HL3 places `launcher.py`, `guard.py`, `host_checks.py`, and `firewall.ps1` under `src/cognia/system/hermes_link/`, where leaf filenames do not begin with `hermes_link`. A single flat `hermes_link` probe file would not prove Hatchling's `exclude = ["hermes_link*"]` removes nested files and non-`.py` assets under a `hermes_link/` directory.
- **Fix:** Specify in HL0 `Red, then green` that the invented tree in `test_wheel_excludes_link_modules` contains both a flat probe (`src/cognia/retrieval/hermes_link_probe.py`) and a nested directory (`src/cognia/system/hermes_link/__init__.py`, `launcher.py`, `firewall.ps1`), asserting all are present before the exclude and absent after.

### F6 — Low (evidence-gap): `w9-hermes-exporter.request.md` omits the `synthetic` flag expectation and assumes access to Cognia plan files (-1)
- **Where:** `w9-hermes-exporter.request.md:5,18-22`.
- **Impact:** The external maintainer works in a separate repository/session. Referring to `PLAN.md`, `DESIGN.md`, `REQUIREMENTS.md`, and wave 1231 design without noting that those excerpts are attached (or inlining HL1's seeded-fault list), and omitting whether delivered exports A and B should carry `synthetic: false` (to exercise link-path real-flag admission per R4) and respect the 16 MiB cap (Q5), risks an extra round-trip.
- **Fix:** State whether A and B should carry `synthetic: false` (invented text for link-path admission) or both variants, note the 16 MiB cap, and either inline HL1's seeded-fault list or state that the referenced plan excerpts are enclosed with the request.

## Follow-ups (non-blocking, 0 points deducted)

- **HL3 focused test list (`STEP9-PREP.md` section 4):** Add `tests/qualification/test_g1.py` to HL3's focused test command (matching `docs/LESSONS.md`, catching any layering error in Phase 2 rather than waiting for full CI).
- **HL2 MCP refusal text & deadline (R9, `docs/LESSONS.md`):** Ensure HL2's MCP server puts the safe error code and message in `content` (not only structured fields) and tests deadline/timeout refusal explicitly.
- **Earliest cheap stop point:** The cheapest stop point is the two-probe Windows Defender Firewall check on the linked standard account (loopback works + unelevated account reads effective firewall/rule state). It needs zero Cognia code. While Q3 rightly does not block HL0/HL2/HL3 code, if the owner answers Q3 early, running those two probes *before* dispatching HL3 code avoids all HL3 coding/review cost if Defender Firewall fails either check.
- **Q4/Q5 interaction with the 10 s discovery deadline:** Cold-parsing and building the in-memory SQLite FTS5 + Korean bigram index on every question (Q4) could approach the 10 s discovery deadline near 16 MiB (Q5). Measure cold-start + index-build time at 16 MiB in HL4, and verify whether Hermes actually starts a fresh MCP server per question (`STEP9-PREP.md` section 7).

## View on Lead's Decisions (Q1, Q2, Q4, Q5, Q6)

- **Q1 (yes, merge link code before first release; re-run release checks on any later RC):** **Agree.** Wheel exclusion (`hermes_link*`) plus `test_shipped_modules_import_no_link_module` keep link modules out of the wheel, and re-running release checks covers the shipped edits in `canon_snapshot.py` and `_windows_job.py`.
- **Q2 (yes, start HL4 wiring/tests with HL0 stand-in exports; repeat final rehearsal with HL1 exports):** **Agree**, after updating `PLAN.md:36` (F2) so the plan matches the decision.
- **Q4 (one link session per question, 3-search limit counted per session; HL4 measures start time):** **Agree as the simplest enforcement boundary**, provided it is written into `DESIGN.md` and `PLAN.md` before HL2 starts (F2) and HL4 verifies both Hermes's per-question MCP lifecycle and cold-index time against the 10 s deadline.
- **Q5 (16 MiB named constant in contract, settled in HL4):** **Agree**, provided it is written into `DESIGN.md` and `PLAN.md` before HL0 starts (F2).
- **Q6 (plan check and maintainer request now; lanes in listed order):** **Agree.** Sending the exporter request (after F6 polish) parallelizes external wait time while keeping Cognia lanes ordered.

## Overlap, Repository, and Backlog 94 Verification

- **Disjoint ownership (proven from blocks + `PLAN.md`):** HL0 (5 files), HL2 (9 files), HL3 (10 files), HL4 (3 files) = 27 unique paths, zero duplicates across all four lanes.
- **Backlog 94 collision check:** `wave-1245/LANE-A-PREP.md` lists 23 touched files (`storage/migrations.py`, `namespace.py`, `publish.py`, `application/schema_refusal.py`, `facade.py`, `evidence.py`, `cli/evidence.py`, etc.). Zero overlap with any file owned by HL0, HL2, HL3, or HL4.
- **Ten corrections in `STEP9-PREP.md` section 2:** Verified against `peer_common.sh:74` (`valid_file`), `pyproject.toml:35-36`, `canon_snapshot.py:170-189,294-296`, `test_canon_snapshot.py:926` (`test_s12_no_switch`), `test_g1.py:300-320` (`CS-1`, `IB-4`, `IB-5`), `_windows_job.py:114-149`, `tests/retrieval/canon_fixtures.py`, `tests/lab/engines/test_engines.py`, `docs/BACKLOG.md`, and `lane_block.py` / `lane_ready.py` / `lane_after.sh` / `lane_go.sh`. All 10 corrections match the repository (with F3 adding the missed exact-allowlist check in `canon_snapshot.py`).
- **Existing vs new file counts in `STEP9-PREP.md` section 4:** Verified exact (HL0: 1/5 exists; HL2: 3/9 exist; HL3: 1/10 exists).

## Checked and NOT_RUN

- **Checked (via `read_file`):**
  - Base rules & method: `ops/lead/workspace/AGENTS.md`, `docs/WORKING-INSTRUCTIONS.md`, `docs/LESSONS.md`, `docs/DECISIONS.md` (lines 180–294), `docs/BACKLOG.md`, `_pkg/plan/wave-1245/LANE-A-PREP.md`.
  - Candidate plan & briefs: `_pkg/plan/hermes-link/{REQUIREMENTS,ANALYSIS,DESIGN,PLAN,STEP9-PREP}.md`, `_pkg/briefs/{w9-HL0,w9-HL2,w9-HL3}.block.txt`, `_pkg/briefs/w9-hermes-exporter.request.md`.
  - Repository files: `pyproject.toml`, `src/cognia/retrieval/canon_snapshot.py`, `src/cognia/retrieval/lexical.py`, `src/cognia/compiler/spans.py`, `src/cognia/domain/anchors.py`, `src/cognia/mcp/stdio.py`, `src/cognia/lab/engines/_windows_job.py`, `src/cognia/lab/engines/llamacpp.py` (lines 1–150), `src/cognia/application/schema_refusal.py`, `src/cognia/application/evidence.py` (lines 660–710), `src/cognia/storage/publish.py` (lines 1–250), `tests/qualification/test_g1.py`, `tests/retrieval/test_canon_snapshot.py` (lines 1–400, 700–957), `tests/retrieval/canon_fixtures.py`, `tests/lab/engines/test_engines.py` (lines 1–400), plus existence checks on `tests/__init__.py`, `tests/system/__init__.py`, `src/cognia/system/__init__.py`, and absence checks on `tests/fixtures/__init__.py`, `tests/integration/__init__.py`, `tests/lab/engines/test_windows_job.py`.
  - Lane tools: `_pkg/tools/{lane_after.sh,lane_block.py,lane_ready.py,lane_go.sh,peer_common.sh}`.
- **NOT_RUN:**
  - `git log` / `git show --stat` / `rg`: not run because command CWD is `review-ag` (not a git repo) and `cd` / `git -C` are disallowed by the ask's tool rules; all file and symbol checks were done directly with `read_file`. `dev` = `main` = `ba45bc7` is taken as stated by the brief.
  - Tests (`pytest`), `pyright`, lane tools, Git writes, peers, providers, and PC/firewall qualification: `NOT_RUN` per brief.
