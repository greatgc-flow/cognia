VERDICT: changes
SCORE: 83/100

# Review P3: read-only Hermes link after fix round 2 (2026-12-30, `dev` `932e4ed`)

Fix round 2 closed the causes of nearly all earlier findings: every shared file, code and kit action is now defined, and the six blocks carry the current design. What blocks now lies where the tests run as one user with invented readings, so it would first show at M1, after all six lanes: purge across two accounts, the runtime copy, the host settings and the model server's start. Owner question Q8 asks for a change this PC does not need, and its "back" command would change a setting that is off today.

Paths without a folder are in `_pkg/plan/hermes-link/`.

## 1. The 16 findings of the two rechecks

| Finding | Status | Where verified |
|---|---|---|
| P2-N1 kit not writable from its block | closed | `DESIGN.md:91-122` (parameters, order, readings, receipt), present word for word in the HLM block |
| P2-N2 administrator code never exercised | closed | `DESIGN.md:93`, `PLAN.md:59-61` (table, injected loop). New gap F7 |
| P2-N3 access lists lost | closed | `DESIGN.md:129-130`, `PLAN.md:170` (HL3B-4) |
| P2-N4 formats undefined | closed | `DESIGN.md:62-89`; HL0 repeats them (`PLAN.md:74`) |
| P2-N5 Hermes interface in no block | closed | `DESIGN.md:152-177`, in all blocks. Input gap F2 |
| P2-N6 M2 without cases and runner | closed | `PLAN.md:186-189,200` (`cases.py`, `trial.py`, endpoint, HL4-7) |
| P2-N7 weak oracles | partly | HL4-1 and the named places are in; HL2-18 is gone. Rule-field reader and Windows temp can still only pass (F5, F8) |
| P2-N8 order statements | closed | `PLAN.md:35-45`; launch lines `STEP9-PREP.md:193-217` |
| P2-N9 owner's part | closed | `PLAN.md:16-19,218-229`. New Q8 errors are F3 |
| P1-F3 Hermes setup without a lane | partly | Owner and interface exist (HL3B); the copy cannot be given Hermes' packages (F2) |
| P1-F5 server end, one session per question | closed | `DESIGN.md:72-73,89,137` |
| P1-F6 cheap stop too late | closed | H0 and M0 (`PLAN.md:212-213`). H0 oracle weak (F8) |
| AG2-F1 purge and install break access lists | closed | `DESIGN.md:129-130` (contents only, no staging) |
| AG2-F2 kit order | closed | `DESIGN.md:95-104`, HLM-1 |
| AG2-F3 HL4-1 passes with broken readers | partly | `PLAN.md:194`; see F8 |
| AG2-F4 receipt fields, base | closed | `DESIGN.md:69`; Ready lines carry `932e4ed` |

13 closed, 3 partly, 0 open.

## New findings

### F1. High. Folders that Python creates privately in `work/` cannot be purged by the operator (-3)
- Where: `DESIGN.md:41,129`; `PLAN.md:170` (HL3B-4).
- Problem: since CPython 3.12.4, `os.mkdir` with mode 0o700 (so `tempfile.mkdtemp` and `TemporaryDirectory`) sets a protected access list on Windows: owner, administrators and system only, no inheritance. Cognia's Python is 3.12.16 and Hermes' is 3.14.9. In `work/` the owner is the linked account. The operator works without elevation, so the administrators entry does not count, and its inheritable entry on `work/` never reaches such a folder. A session ends by closing a Job, which kills processes before they remove temporary folders.
- Impact: purge cannot list or empty such a folder, so `NOT_PURGED` keeps the link closed (M1 replacement, or the recovery after the closed window). No test sees it: all run as one user. Based on CPython's documented change; not tried here, and which folders Hermes makes this way was not checked.
- Fix: in DESIGN, Processes: after closing a question's Job, and again at each start before the marker, the launcher (as owner) resets the access lists under `work/` to inherited. After a forced exit the recovery is: one start under the linked account, then purge; say so in Replacement 1. Add an HL3B or HL3 test with a `mode=0o700` folder whose list is inherited again afterwards, and let M1 check the purge after real runs and after the closed window.

### F2. High. The runtime copy has no source for Hermes' packages (-2)
- Where: `DESIGN.md:54,177`; `PLAN.md:177` (HL3B-12).
- Problem: `FILE` names `python` and `packages` for Cognia, but for Hermes only `hermes` and `hermes_python`. The trial uses a virtual environment (`hermes-trial/STEP12.md:38`), so base Python and packages are two folders. The design asks for "its base Python with its packages" with one input. Also, `packages` for Cognia is the whole development environment (4.4 GB measured), including `_editable_impl_cognia.pth`, which points into the closed repository; Q7 says the root needs room for one copy of the model.
- Impact: HL3B's tests pass on invented folders; at M1 Hermes does not import, or its writer invents a field that HL4 and the agent do not know.
- Fix: add `hermes_packages` to `FILE` and name both target places (`.../Lib/site-packages`); leave out editable `.pth` and direct-URL records, and test that; state the size in Q7 (environment plus Hermes plus model), or build a small package folder for the link from its real dependencies.

### F3. High. Q8 and the start rule ask the owner for changes that the invented trial does not need, and the "back" command is wrong here (-3)
- Where: `PLAN.md:19`; `DESIGN.md:141`; `PLAN.md:179` (HL3B-14).
- Problem: read without elevation on this PC: hibernation is already off (`HibernateEnabled=0`), and no volume is listed as protected for restore points (not confirmed with administrator tools). `powercfg /h on` "back" would switch on a feature that was off, with a hibernation file of several GB. The question also omits that turning System Protection off for a drive deletes its existing restore points, and that `powercfg /h off` also removes Fast Startup. With invented text there is nothing that hibernation or a restore point could revive.
- Impact: the owner may change system settings for nothing, or end in another state than before; a "no" blocks the whole trial.
- Fix: (1) the host-setting refusals of R7b and `BACKUP_ON` apply when the record's export is real (`synthetic: false` is what the maintainer's files carry, so tie it to a field of the record set at the gate, for example `real`, not to the header flag); with invented text the launcher records them as readings and continues. (2) Move Q8 to the gate. (3) At that point the kit or an operator command first prints the present state, asks only for what differs, and gives the undo as "restore the printed state". (4) Name the restore-point deletion.

### F4. Medium. Several host readings have no definition and nobody who can make them good (-2)
- Where: `DESIGN.md:85,141`; `PLAN.md:178-179,194`.
- Problem: DESIGN does not say which value is good, or where it is read, for `DUMPS_ON`, `INDEXING_ON` and `RESTORE_POINTS_ON`, nor where the repository, sync and backup roots of `ROOT_UNSAFE` come from (no field in `FILE` or the receipt). Crash reports are on by default. On this PC the machine-wide `LocalDumps` key also exists (program subkeys only), and by Microsoft's documentation its presence turns local dumps on for every program. No kit action and no owner question changes either.
- Impact: HL3B and HL4 writers guess. Either M1 refuses with `DUMPS_ON` and no step can fix it, or the reader calls "on" good. With an empty root list the overlap refusal can only pass.
- Fix: a table in DESIGN, Storage: per code the place read, the good value, who sets it, the undo. For dumps say what is accepted (machine-wide `LocalDumps` is not the link's to change; disclose at the gate, or add the linked account's own WER switch and state that it does not cover `LocalDumps`). Give the roots as input (receipt field), or drop that half and rely on the owner's `-BackupExcluded` plus a `.git` walk up from the root.

### F5. Medium. The outside-write check cannot see one of its places and is never shown to work on the PC (-2)
- Where: `DESIGN.md:142`; `PLAN.md:199` (HL4-6), `:214` (M1).
- Problem: a standard user may create files in the Windows temp folder but may not list it (on this PC even the unelevated listing is denied). `trial.py` runs as the linked account. HL4-6 uses temporary folders for the places, and M1 passes on "no outside write", which a scan that sees nothing also gives. R7c says a planted outside file is found.
- Impact: R7c can only pass on the PC.
- Fix: the self-check plants a file in the account's own profile folder, the public profile and the shared program data folder, requires each to be found and removes it. A place that cannot be listed gives a failing line, unless DESIGN names it as not covered: drop Windows temp from the list and disclose it, or let the kit deny the account writing there (with undo).

### F6. Medium. Nothing says when the model server is ready (-2)
- Where: `DESIGN.md:136-137`; `PLAN.md:135,141-150,189`.
- Problem: the launcher starts the model server and then Hermes. No readiness test, limit or code exists; the trial used the health route with 180 s (`build4.py:552-567`). The stand-in endpoint offers only `/v1/chat/completions`. The server's start check needs the listener to be `model_pid`.
- Impact: every test with an instant stand-in passes. At M2 the model is still loading: `ENDPOINT_MISMATCH` or the first question's time goes to loading.
- Fix: DESIGN: the launcher waits until `model_pid` listens on the port and a named route answers 200, at most N seconds, else `LINK ERROR` with its own code; the stand-in serves that route; add an HL3 test with a slow stand-in.

### F7. Medium. A half-done action stays behind, and a failed first probe still leads to the drive-wide deny entry (-2)
- Where: `DESIGN.md:95-107`; `PLAN.md:61` (HLM-3).
- Problem: `link-root` (create, set lists, copy) and `deny` (several drives) are multi-command actions. HLM-3 and "the undo of what it made" undo completed actions; the failed one is left. A link root created but without the account's entry is then refused by `-Undo` ("a link root whose access list names that account"), and `-Apply` refuses because it exists. Separately, the table runs `rule` and `deny` even when `probe-before` already failed.
- Impact: the owner is stuck with a folder or an entry no command removes; drive D is rewritten although the measurement was already lost.
- Fix: a failure runs the undo of the failed action too (every undo idempotent); create the root with its access list in one step, so ownership is testable; HLM-3 asserts the failed action's undo. A bad `probe-before` stops and undoes before `rule`.

### F8. Low. Three oracles can still only pass (-1)
- HL4-1 (`PLAN.md:194`): the rule-field reader is tested only with an absent rule, so "always absent" passes. Read one existing built-in rule and compare with the test's own query.
- H0 (`PLAN.md:212`): a copied Python run in the normal account can import `hermes_cli` and `mcp` from the original folders. Require `sys.prefix` and every module path under the scratch folder. Its second clause uses the trial's shared home, so a new home per question is tried only on the first call: run two calls with two new homes.
- HL3B-13 (`PLAN.md:178`): see F4.

## Sample of further pass clauses

| Clause | Proved by | Can it only pass? |
|---|---|---|
| R2b | HL1-5 | No; seeded faults |
| R5f | HL2-11 | No; a planted change is found |
| R6c | HL3B-5, HL3B-7 | No in one account; blind to F1 |
| R7a | HL3B-13, M1 | Overlap half can (F4) |
| R7c | HL4-6, M1 | On the PC yes (F5) |
| R8a | HLM-5, HLM-6, M0 | No; M0 compares before and after |
| R8e | HL2-16, HL3-15, HL4-7, M2 | No; HL4-7 does not show that a read of the unrelated entry fails case 3, so add that wrong evidence line |
| R9a | HL2-15, HL3-6, HL4-3 | No |
| R12b | HL3B-15, HL4-1, M1 | No; both sides of the deny entry are read |

## 2. What fix round 2 added

- Shared formats and codes: defined once in DESIGN, repeated as contract data in HL0, writer and reader named. Consistent apart from F2 (missing input), F4 (readings) and F6 (readiness).
- Ownership: the six blocks hold the current REQUIREMENTS, DESIGN and their own PLAN section word for word; no path is owned twice.
- Administrator code: the loop and the access-list function run without rights (HLM-2, 3, 8). The other command texts are only parsed; their first real run is M0, with undo. That is acceptable once F7 is fixed.
- Owner's part: what is typed, seen and undone is exact for M0 and M1 to M3, apart from Q8 (F3).
- Cuts: none removes something a requirement needs.

## 3. The two mechanics

**(a) Folders and access lists.** Install and replacement now keep the folders and their lists, which is right: the link root does not inherit, files inherit, the deny entry does not reach below it. Crash recovery rests on `session.json` and purge. The weak point is what the linked account itself creates in `work/` (F1). Partial `-Apply` is F7.

**(b) Order and cheap stop.** HLM, HL0, HL2 and H0 need no account; HL3 and HL3B need only HLM merged; M0 creates the account and is the stop. HL4 waits if M0 failed. That is sound. M0 tests PowerShell, not Python or Hermes under the account; those are first tried at M1 after all six lanes. A cheap addition is a follow-up below.

## 4. Owner questions

| Q | Needed for an invented trial? | Recommendation | Cost of "no" | Lighter way |
|---|---|---|---|---|
| Q3 administrator session | Yes: account, rule, access entries | Right: yes | No trial, no real-path evidence | None that proves R8a and R12 |
| Q5 deny entry on data drives | Yes under R12a: a new account can otherwise write there | Right: yes. The rewrite of access data on every file is stated | No trial (`CLOSED_PLACE`) | A per-program firewall rule without a new account would spare this and Q6 but proves a different design; not recommended |
| Q6 owner starts the runs | Yes: no stored password | Right: yes, five starts | No M1 to M3 | None needed |
| Q7 link root on drive D, outside backup and sync | The folder yes; "outside backup and sync" only matters for real text | Right: yes | Another location; a backup copy of invented text costs nothing | Ask the location now, let the backup condition bind real text only (F3). State the real size (F2) |
| Q8 hibernation and restore points off | No | Wrong as asked: not justified for invented text, hibernation is already off, "back" would turn it on (F3) | Today: the whole trial refuses to start | Read the state; ask at the gate, only for what differs |
| Q1, Q2, Q4 at the gate | Yes, for real data | Right | The link stays closed | None |

The requirement behind Q8 (R7b) is justified for real text: a withdrawn passage must not come back from a hibernation file or a restore point. It does not justify changing this PC's settings for a trial with invented text.

## 5. Heavier than needed

- R7b and `BACKUP_ON` as start conditions of the invented trial (F3).
- A full 4.4 GB development environment in `runtime/` (F2).
- Nothing else worth a cut: the kit's table and loop, the evidence file and the cases are each used by a clause.

## Follow-ups (not scored)
- M0 could also start the copied Python as the account and import `mcp`; it would move the largest unproven point from M1 to the first owner session.
- "Outside target: any port" gives a false `OUTSIDE_BEFORE` if the router drops silently; report that as not measured and retry with `-ProbeV4`, not as the plan's stop.
- Ask the password twice; a typo otherwise shows only at M1.
- The probes must start with the link root as working folder, because the workspace is closed to the account after `deny`.
- `prepare` run twice: say whether it empties `runtime/` except `kit/`.
- The request to the maintainer names a workspace path; keep it out of public copies.

## Checked
- Read: the brief, both rechecks, `rev-w9plan.md`, `REQUIREMENTS.md`, `DESIGN.md`, `PLAN.md`, `STEP9-PREP.md` from "Decisions" on; parts of the HLM block, `hermes-trial/runner/build4.py`, `STEP12.md`, `STEP4.md`, `_windows_job.py`.
- Commands: `date`, `ls`, `wc`, `grep`, `sed`, `du` of Cognia's `site-packages`, `pyvenv.cfg`, `git log --oneline -3`; a Python one-liner comparing each block with REQUIREMENTS, DESIGN and its PLAN section (all true); read-only PowerShell queries of the hibernation flag, restore-point client list, error-reporting and `LocalDumps` keys, and a listing attempt on the Windows temp folder.
- Not opened: `ANALYSIS.md` beyond searches, `Keys`, sealed material, `_pkg/private`, any knowledge base, the Hermes installation.

## NOT_RUN
- No test, lane, launch line, `lane_ready.py`, block generation or coverage script. The coverage claim of 46 clauses was not regenerated.
- Nothing on accounts, access lists, firewall, a copied Python or Hermes was tried. F1 and the `LocalDumps` effect rest on vendor documentation as I know it, not looked up today.

## Delta look (2026-12-30)

DELTA: approve
Plan score now: 93/100 (83 before fix round 3)
READY HLM: 93/100
READY HL0: 87/100 (one fix before its launch, D1; then a look at that change only)

Scope: fix round 3 (`STEP9-PREP.md`, "Fix round 3"), not a new full check.

### Earlier findings

| Finding | Status | Where verified |
|---|---|---|
| F1 private folders | closed | `DESIGN.md` Private folders and Replacement 1; HL3-16 (`PLAN.md:155`); M1 purges after both runs |
| F2 Hermes packages | closed | `prepare` row and Runtime; HL3B-12; size in Q7. That 38 packages suffice is from metadata only |
| F3 Q8 and start rule | closed | Storage table, record field `real`, HL3B-14, Owner gate 3; Q8 gone |
| F4 undefined readings | closed | Storage: place, good value and who changes it, per code |
| F5 outside-write check | closed | Outside writes; HL4-6 |
| F6 model readiness | closed | Ready model, `MODEL_NOT_READY`, HL3-17 |
| F7 half-done kit action | closed | Setup kit, safe to repeat; HLM-3, HLM-6 |
| F8 weak oracles | closed | HL4-1, H0, HL4-7 |
| P2-N7, AG2-F3, P1-F3 | closed | as F8, F5 and F2 |

The two other solutions are at least as good.
- F1: the launcher, as owner, resets the lists without elevation, and the extra start is asked only after `NOT_PURGED`. It was tried in one account; two accounts stay for M1.
- F4: no list of repository, sync and backup roots. A `.git` walk can be tested, and backup and sync rest on the owner's word at the gate, where they matter. This is better than a list nobody fills.

Nothing the round touched is broken. A script compared REQUIREMENTS, DESIGN and each PLAN lane section with the six blocks (all match), and each clause of REQUIREMENTS with the lane and run rows against the coverage index (46 clauses, 68 lane tests and 10 seeded faults, no difference). The `Owned:` lines are 41 with no duplicate. The order stands in one table; the new sentence on the later lanes agrees with it and with the launch line.

### Launch readiness

Both blocks hold their owned files and each test with red cause and oracle. Neither asks an agent for a password, an administrator action, a system setting or real data. HLM's only real runs are folder texts and the access-list function on temporary folders; `-Apply` and `-Undo` of `setup.ps1` are forbidden.

The owner questions Q3, Q5, Q6 and Q7 can each be answered in one line, and each recommendation is right. The count of five starts in Q6 matches M1 to M3.

### Findings

**D1. Medium. Blocks the launch of HL0. The contract lacks what later lanes are told to read from it (-4 plan, HL0 87).**
- Where: `PLAN.md`, lane HL0, Contract symbols and HL0-5 (`w9-HL0.block.txt:22,30`); HL2-3 and HL2-4 (`PLAN.md:113-114`); HL3-14 (`PLAN.md:153`).
- Problem: HL3-14 takes "every case of the contract", but no symbol holds cases; HL0-4 writes them into HL0's own test. HL2-3 takes "the hand-counted lines of the contract" and HL2-4 "each fixed query", but the HL0 block does not say that export A needs blank, CRLF, English, Korean and mixed-script lines, or any query. Its writer sees no other lane's section. HL2 and HL3 do not own `contract.py`. Also `write_allowlist` defaults to recipient `any`, and HL0-5 does not ask for `local`.
- Fix: add to Contract symbols `REPLY_CASES` (name, reply, evidence lines, outcome; at least one per outcome, one line off, and one per-call refusal that still gives an answer) and `QUERIES` (query, label, line); say that A holds a blank line, a CRLF line and English, Korean and mixed-script lines, each query with a hand-counted line. HL0-4 runs `check_answer` over `REPLY_CASES`. HL0-5 also loads both allowlists with `recipient="local"`, refuses them for `cloud`, and finds each query's text on its line. Regenerate the HL0 block.

**D2. Low. Does not block; fix in the HLM lane (-2 plan, HLM 93).**
- `DESIGN.md`, Setup kit, `probe-before` and `receipt`: a bad first probe aborts before the receipt step that prints the verdict. M0 expects the owner to read `STOP` with codes (and `OUTSIDE_BEFORE` alone decides the retry). Fix: the loop prints verdict and codes on this abort too; HLM-3 asserts it.
- Canary: "touches only its own" has no ownership test for the canary folder. Fix: it is ours only if it holds nothing but the kit's invented file.
- Two parts of the kit have no test: folders with their own access list in `closed_places` (add an invented one to HLM-1), and the restore-point reading in the receipt (a function on invented readings, in HLM-6).

**D3. Low. Does not block; at the short check of HL3 (-1 plan).**
- `DESIGN.md`, Replacement 1: after a forced exit the marker is still there, so the freeing start refuses with `SESSION_OPEN`, not "because the record is disabled". Correct the sentence.
- `DESIGN.md`, Private folders: add `/L` to `icacls /reset /T`, so that a link in `work/` is not followed.

### Checked and NOT_RUN

- Checked: `STEP9-PREP.md` from "Fix round 3"; `DESIGN.md` whole; `PLAN.md` owner questions, order, HLM and HL0 rows and the changed rows of HL3, HL3B, HL4, the runs and Owner gate 3; the heads of the HLM and HL0 blocks; `canon_fixtures.py` writers and texts; `pyproject.toml`; `test_ports.py` (an offline wheel build exists); the Ready pattern of `lane_ready.py`.
- Commands: `date`, `wc`, `grep`, `sed`, `git log -1` (`932e4ed`), `uniq -d` on the `Owned:` lines, one `python -I` script for the blocks and the coverage index.
- NOT_RUN: tests, lanes, `LANE_CHECK_ONLY=1`, `lane_ready.py`, the writer's coverage and block generators; the access-list reset, the package set, Hermes, accounts, firewall and the Storage readings on the PC. `ANALYSIS.md` and the request were not reread.

## Look at D1 (2026-12-30)

READY HL0: 93/100

- **D1 is closed.** The HL0 contract now carries what HL2 and HL3 read from it: `QUERIES` (HL2-3, HL2-4), `REPLY_CASES` (HL3-14), the lines export A must hold, and allowlists for `local`. Each is defined once, in Contract symbols, and the seams of HL2 and HL3 name them. Without the symbols HL0-4, HL0-5, HL2-3, HL2-4 and HL3-14 cannot pass. The product counts one line per LF or CRLF break (`canon_snapshot.py:266`), so a hand-counted line per query is the right oracle. The regenerated `w9-HL0.block.txt` holds the present lane section, DESIGN and REQUIREMENTS.
- **D2 landed.** The three items stand in lane HLM and in its block, asserted by HLM-1, HLM-3 and HLM-6.
- **D3 is a named item** of the check of HL3 before its Ready line (`PLAN.md`, Ordered lanes). DESIGN changes then; regenerate the HL3 block after it.

**E1. Low. Does not block the launch (-2).**
- Where: `PLAN.md`, HL0-4 and HL0-5.
- Problem: the tests check each entry that is there, not that the required ones are. A `QUERIES` without a Korean or mixed query, or without a blank or CRLF line, and a `REPLY_CASES` without the refused-call case pass. The requirement itself is stated in Contract symbols, which the writer and the lane reviewers see.
- Fix, before the launch or in the lane's review: HL0-4 also asserts that every value of `OUTCOMES` occurs, plus the one-line-off and refused-call cases; HL0-5 that `QUERIES` has an English, a Korean and a mixed query and that A has a blank and a CRLF line before a queried line. If edited now, regenerate the block.

Checked: the record "After the delta look", lane HL0 and the changed rows of `PLAN.md`, the HLM, HL0 and HL3 blocks by search, `line_spans`; one `python -I` script (all six blocks match) and `uniq -d` on the `Owned:` lines (no duplicate). NOT_RUN: tests, lanes, `lane_ready.py`.
