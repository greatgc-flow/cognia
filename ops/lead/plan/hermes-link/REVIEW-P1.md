VERDICT: changes
SCORE: 78/100

# Review P1: read-only Hermes link, assembled plan (2026-12-30, against `ba45bc7`)

The lane mechanics are sound: the named files and symbols match the repository and the owned lists do not overlap. The gaps are between the design and the lanes. Several safety properties in DESIGN have no lane, file or test, so HL0 to HL3 could all pass and HL4 would still have nothing to rehearse.

## Findings

Paths without a folder are in `_pkg/plan/hermes-link/`.

### F1. High. Replacement and withdrawal have no implementing lane (-4)
- Where: `DESIGN.md:21-22`; `REQUIREMENTS.md:12` (R6); `PLAN.md:52-56`, `:62-66`, `:72-75`.
- Problem: the operator lock, durable grant close, session-active marker, crash recovery, workspace purge with absence check, staging and final atomic binding update are in no owned file and no HL2 or HL3 test. HL4 owns only the wiring, the server entry point and one integration test, yet must "verify purge", rehearse an interrupted update and a locked file.
- Impact: R6 cannot be met. An HL4 writer would either purge inside the test (the check then verifies its own deletion and can only pass) or edit unowned paths.
- Fix: give the lifecycle one owner, for example `src/cognia/system/hermes_link/lifecycle.py` in HL3 (lock, marker, purge, verify, install, publish binding) with tests `test_uncleared_marker_keeps_link_closed`, `test_locked_file_fails_purge_and_stays_closed`, `test_interrupted_install_stays_closed`, `test_no_stage_before_old_tree_is_gone`. Name what the operator does by hand and what writes the control record. HL4 only rehearses that code.

### F2. High. Nothing establishes or checks that the linked account is shut out (-3)
- Where: `DESIGN.md:31` ("Give the linked account no access"), `:29`, `:9`; `PLAN.md:63-64`.
- Problem: `icacls D:` shows `Authenticated Users:(OI)(CI)(IO)(M)` on the data drive root. A new standard account is an authenticated user, so it would by default be able to modify whatever on D: inherits from the root (subfolders not checked). No step, lane or test removes or probes this. `test_unsafe_storage_roots_are_refused` judges where the link stores things, not what the account can reach.
- Impact: a write path into the linked side and into the knowledge base, the control record ("protected from Hermes"), the link code and the venv could exist while every planned test is green. This occurs in ordinary use of this PC.
- Fix: add to DESIGN and HL3 an explicit access list (knowledge base, keys folder, repository, control record: no access or read only) and a qualification probe run under the linked account that must get access denied on each, using canary files the owner places rather than real content. The guard or host check refuses if a probe succeeds. The ACL change itself is an owner step and belongs in the Q3 administrator session.

### F3. High. "Hermes setup" has no lane: profile, instructions, ACLs, runtime for the linked account (-3)
- Where: `REQUIREMENTS.md:11-15` (Part "Hermes setup" in R5 to R9); `DESIGN.md:29`; `PLAN.md:62`, `:72`.
- Problem: no owned file creates the locked Hermes profile (two tools only; memory, resume, telemetry, prompt cache, logging off), the three-search / `NOT FOUND` / cite instruction, or the profile ACLs. The guard only compares a digest of a profile nobody builds. The link is excluded from the wheel, and no step says how link code, Python, Hermes and the model reach the linked account.
- Impact: HL4 cannot start a session without inventing this. The "locked profile" has no test that fails without it.
- Fix: add to HL3 (or a small HL3b) a profile template and renderer under `src/cognia/system/hermes_link/`, a test that the rendered profile has exactly the listed settings, and a written install step (source checkout plus venv, read only for the linked account).

### F4. Medium. Reply-side rules have no component; deadline and link error have no test (-2)
- Where: `DESIGN.md:32`; `REQUIREMENTS.md:14-15`; `PLAN.md:56`, `:79-81`.
- Problem: "strip terminal controls from excerpts and replies", "require supported answers to cite returned evidence", "surface failures as link errors" and "a deadline" concern Hermes' final answer and session. The MCP server never sees the reply. `test_terminal_controls_are_stripped` covers excerpts only; the citation oracle lives in `tests/`; no test names the deadline or a timeout (R9 asks for a fake-client timeout test).
- Impact: injection cases 1 and 3 would pass or fail on model behavior alone. In real use a forged citation or escape sequence in a reply reaches the screen.
- Fix: the launcher reads Hermes' output, strips controls, checks citations against the session's returned targets (the server writes them to the disposable root) and prints answer, `NOT FOUND` or link error. Add `test_reply_controls_are_stripped`, `test_unreturned_citation_is_flagged`, `test_deadline_ends_session_as_link_error`. If enforcement is not wanted, narrow R8, R9 and DESIGN and disclose it at the gate.

### F5. Medium. The launcher cannot learn that the MCP server ended; one session per question is not designed (-2)
- Where: `DESIGN.md:28` ("exits when the MCP server ends"); `PLAN.md:54`, `:66` (`test_exits_when_the_server_ends`), `:73`; `STEP9-PREP.md:108`.
- Problem: Hermes spawns the stdio server, so the launcher has no handle to it. The HL2/HL3 seam defines only the guard hook. If Hermes restarts a server that exited, the three-search count starts again. Nothing makes a launcher run serve exactly one question (Q4).
- Impact: the two lanes build halves that do not meet; a refusal exit may leave the model running; the budget can reset.
- Fix: state the signal in DESIGN, for example a named mutex held by the server (abandoned on a crash too), created and waited on by HL3, taken by HL2/HL4. The launcher takes one question on stdin, runs Hermes one-shot (the trial already used `hermes chat --oneshot`), and tears the Job down. A second server start in the same Job refuses. Name a test for each.

### F6. Medium. The cheap stop point comes after the lanes (-2)
- Where: `PLAN.md:63`; `DESIGN.md:27`; `STEP9-PREP.md:107`.
- Problem: loopback under the rule, unelevated rule and profile-state reads, their latency, and the F2 access probes need no lane code. The plan measures them inside HL3's PC qualification, after HL0, HL2 and HL3 are built. "Account before HL3 merges" cannot be enforced, because `lane_go.sh` merges by itself after approval.
- Impact: a failure that "stops the plan" is found after the two product lanes are merged.
- Fix: add step M0 before HL2 and HL3: owner creates the account and installs the rule; a short probe script measures loopback, non-loopback block, standard-account reads and their time, access denial, and whether Hermes one-shot starts a fresh server per question. Q3 still does not block HL0 or the request to the maintainer. If the owner defers Q3, the lead states that HL2 and HL3 proceed at that risk.

### F7. Medium. R7 and R8 checks without a test (-2)
- Where: `PLAN.md:64`, `:66`; `DESIGN.md:28-31`.
- Problem: hibernation off, crash dumps and reports, search indexing, restore points and backup exclusion have no named test. Neither have profile edit and replacement denial (promised in "Work and exit check"), the out-of-Job gateway refusal, or a full teardown including a gateway-like grandchild (check `test_forced_exit_ends_every_child` uses one). All readers are fake, so the real Windows readers never run before the hand qualification, which covers only the firewall. Reading restore points normally needs elevation.
- Impact: these protections can be missing or always "pass" with all lanes green.
- Fix: one refusal test per host setting (bad and unreadable state), an ACL test with a deny entry on a temp folder, the out-of-Job test; list every real reader in the hand qualification; say which settings the owner reads in the administrator session because the standard account cannot.

### F8. Medium. Who acts under the linked account is not said (-1)
- Where: `PLAN.md:63`, `:75`, `:85`; `STEP9-PREP.md:38`, `:42-51`.
- Problem: the qualification, the rehearsal and the 14-case model run happen under the linked account, which needs its password. No agent handles it (Q3), but the plan does not say that the owner must sign in or type it for each run. Section 3 lists only the administrator step.
- Impact: an HL4 runner started by an agent in the lead account would not be under the rule, or an agent would be asked for the password.
- Fix: add to section 3 and PLAN: the owner starts every run under the linked account with one command; agents only read the content-free result files. Say how `heavy.lock` is honoured across accounts.

### F9. Medium. The request to the maintainer is not yet answerable alone (-2)
- Where: `_pkg/briefs/w9-hermes-exporter.request.md:5`, `:20-24`.
- Problem: it points to `PLAN.md`, `DESIGN.md`, `REQUIREMENTS.md` and "section 2.2 to 2.4 of the wave 1231 design" without paths; the seeded faults are only listed by reference; the contract module "comes with HL0" although the request goes first; the delivery folder is unnamed; it does not say whether A and B carry `synthetic: false` (the shape the link must admit), which the plan's own exports carry in both variants. R2 variants and R3's repository identity in the report are not spelled out.
- Privacy: I found nothing private in it.
- Fix: give the paths (or attach the excerpts), copy the seeded-fault list into the request, state the `synthetic` value, grade values and allowlist fields, name the folder.

### F10. Low. Contract constants and blocks (-1)
- Where: `PLAN.md:39`, `:52`; `STEP9-PREP.md:109`; `_pkg/briefs/w9-HL2.block.txt`, `w9-HL3.block.txt`.
- Problem: limits and control-record fields are frozen in `tests/fixtures/hermes_link/contract.py`, which `src/` cannot import, so Q5's "constant of the contract" becomes a copy that can drift. Neither block names that file, its record fields or the guard reason codes. "The exporter handoff is generated from this module" has no generator, and the request is already hand-written.
- Fix: name the contract path and its symbols in both rows; put the constants in product code and require an HL2 test that they equal the contract's; drop the "generated" sentence.

### Follow-ups (not scored)
- `firewall.ps1` is never run and nothing ties its rule name and fields to the guard's expectation; a text test in HL3 would do it.
- `test_guard_cases_cover_every_check` tests the fixture against itself; low value.
- HL3 is large (Job, launcher, guard, six host settings), more so after F1 and F3; consider splitting.
- The wheel is excluded; a source distribution, if ever published, would carry the files. The repository is public anyway and only invented text is allowed.

## Lead decisions

- **Q1 yes: agreed.** `canon_snapshot.py` and `_windows_job.py` ship, so the release recheck is required.
- **Q2 yes: agreed**, for wiring and tests, but only after F1, F3 and F5 give HL4 something to wire. Repeat the rehearsal with the maintainer's exports.
- **Q4: agreed in principle**, but it is a decision without a design element or test (F5). Count in the server and enforce one question per Job in the launcher.
- **Q5: agreed** (16 MiB, estimate, settled by measurement), with the constant in product code (F10).
- **Q6: agreed**, with two changes: fix the request (F9) before handing it over, and put M0 (F6) before HL2 and HL3.
- **Q3 (owner, open):** the plan's lanes do not depend on it formally. Cost-wise the answer is wanted before HL2 and HL3, not only before HL3 merges.

## Other judged points

- **Purpose and safety:** invented-only trial is reachable; default loads and the evidence CLI stay refused; no agent is asked to do an administrator action or read real data. Open: F1, F2, F3, F8.
- **Repository:** confirmed: `load_allowlist(recipient="local")` accepts `any`; a higher 1.x schema parses; `test_s12_no_switch` fixes the three parameters; `canon_snapshot.py` is under CS-1; `_windows_job.py` starts one process per Job with null handles; `tests/integration/` is absent; `4eb2f3f` is in `ba45bc7`; `valid_file` accepts three root files; `system` to `lab` breaks no `test_g1.py` rule. The diff `1188968..ba45bc7` touches no HL0, HL2 or HL3 owned file. Backlog 94 (`publish.py`, `schema_refusal.py`) does not collide: the link uses no ledger. I found no wrong correction among the ten; correction 10 rests on `LANE-A-PREP.md`.
- **Lanes:** `Owned:` lines of the three blocks have no duplicate. `tests/lab/engines/test_windows_job.py` is new and has no basename clash seen. HL0 then HL2 with HL3 is a sound order. HL1 is rightly a request (another repository and session).
- **Start table (section 3):** HL0, HL2 and HL3 code are right. "HL4 wiring and tests" also needs HL2 and HL3 merged, and F1, F3. It omits the owner's sign-in (F8).
- **Elegance:** reusing the lexical index and the Job code is good; the separate wiring module is justified by the import rules. No needless special case found.

## Checked

- Read: the four plan files, `STEP9-PREP.md`, the request, the HL0 block head, HL2 and HL3 lane rows; parts of `test_g1.py`, `canon_snapshot.py`, `canon_fixtures.py`, `_windows_job.py`, `llamacpp.py`, `mcp/stdio.py`, `pyproject.toml`, `lane_after.sh`, `lane_go.sh`, `lane_block.py`, `lane_ready.py`, `peer_common.sh` (`valid_file`), `SCORE3.md`, `LANE-A-PREP.md`.
- Commands: `git log`, `git ls-files`, `git diff --stat 1188968 ba45bc7`, `git merge-base --is-ancestor`, `grep`, `sed`, `ls`, `diff`, `sort | uniq -d`, `icacls D:` (root only), `date`.

## NOT_RUN

- No test, lane tool, block generation, wheel build or launch command; the HL0 wheel trial and the `READY HL0` trial were not repeated.
- Folder access rules below `D:`, and where the knowledge base lives: not looked at.
- Hermes behavior (server restart, one-shot start of a server), firewall behavior and unelevated reads: not tried.
- `LESSONS.md` only its last rows; the planning case of the working instructions only by search; line numbers in ANALYSIS not rechecked; the full blocks were not read line by line beyond their lane rows and embedded documents.
