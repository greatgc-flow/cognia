# Step 9: launch preparation

**In force: [Offline fix](#offline-fix-2026-12-30) and [Offline split](#offline-split-2026-12-30) at the end, and the plan files. Everything above them is history. All earlier Ready lines, launch lists, carry lists and question lists in this file are void.**

Prepared 2026-12-30 against `dev` = `main` = `ba45bc7`. No lane was started; no tests, peers or Git writes. Paths are relative to the workspace folder.

## 1. Findings of the last score

Last score: round 3, 96/100, approve, three findings, none blocking. None was in the plan yet; all three are now.

| Finding | Worked in |
|---|---|
| 3.1 A rule can stay present while the firewall itself is off (-2) | DESIGN, Result check: firewall on for every active profile, and the rule active with the expected action, direction and account. HL3 test `test_firewall_off_on_an_active_profile_refuses`. R8 names it. |
| 3.2 Who owns the guard hook between lanes 2 and 3 (-1) | HL2 exposes the hook, HL3 supplies the checks. HL4 does the wiring, where the finding named lane 3: `mcp` may import only `application` and `contracts`, and `system` may not import `application` (`tests/qualification/test_g1.py`, rules IB-4 and IB-5). |
| 3.3 Relative link to the score folder (-1) | Plain text. |

## 2. Drift and corrections

Backlog 94 does not collide with step 9: it changed none of the files that a lane owns. The reader, the lexical index and the span code are unchanged since the plan was written.

| Seen in the repository | Correction |
|---|---|
| The lane tools accept only `src/`, `tests/`, `static/` and three root files, so `tools/hermes_link/` cannot be a lane path | Launcher and guard go to `src/cognia/system/hermes_link/`; the evidence runner is a lead tool in `run/` of this folder |
| Everything under `src/cognia` goes into the wheel, but the link stays out of the first release | One name pattern `hermes_link*`, excluded in `pyproject.toml` (HL0). Tried on an invented tree: the probe files are in the wheel without the line and absent with it |
| The plan named folders, not files | Exact file lists, test names and red causes per lane |
| `load_allowlist(recipient="local")` also accepts `any`, and the parser accepts later 1.x schemas | The link checks for exactly `local` and `1.0` itself (HL2) |
| `test_s12_no_switch` fixes the parameters of `load_snapshot`; `canon_snapshot.py` may import only the standard library | Shared parser stays in that file, span adapter in a new one, a disposition row in `test_g1.py` |
| Job Object code already exists in `src/cognia/lab/engines/_windows_job.py`; it starts one process per Job and gives it no input or output | HL3 extends and reuses it. DESIGN now says "Job members at creation" instead of "assign while suspended" |
| `tests/integration/` does not exist | HL0 creates it |
| Export files stored in Git could change bytes at checkout | HL0 builds them in code |
| Backlog 92 is closed (`4eb2f3f`); some line numbers in ANALYSIS have moved | Noted in ANALYSIS |
| `lane_block.py` found no lane in the plan of wave 1245 | Lanes now have headings and `Owned` rows that it reads, so `lane_after.sh` can build the blocks and check readiness and overlap itself |

For the next docs lane: `docs/BACKLOG.md` section G still asks who writes the exporter; the decision of 2026-12-28 answers it.

## 3 to 6. Dependencies, lanes, rescore, questions

Replaced by [Fix round 1](#fix-round-1-2026-12-30). The two checks quote the earlier text.

## 7. Not checked in the first preparation

- No test, lane tool or launch command was run, and no lane started, apart from the block, ready and wheel trials named above. `LANE_CHECK_ONLY=1` is `NOT_RUN`.
- Loopback under the rule, reading firewall state without elevation and the time of that reading before each result: `NOT_RUN`.
- Whether Hermes starts a new MCP server per question: not tested; Q4 rests on the trial record.
- The state of the exporter in the other repository: not opened.
- Line numbers in ANALYSIS were not rechecked one by one.
- The copy of the plan under `cognia/ops/lead/` is now older than this one; the lead refreshes it.

## Fix round 1 (2026-12-30)

Input: `REVIEW-P1.md` (78/100, F1 to F10, here P1) and `review-ag/REVIEW.md` (84/100, F1 to F6, here AG), plus the lead's five directions. All 16 findings are accepted. In three places the solution differs from the proposed one; the reason stands in the row.

### Findings

| Finding | Change |
|---|---|
| P1-F1, AG-F1 replacement without a lane | DESIGN, Replacement and proof: five steps, one owner `lifecycle.py`. PLAN, lane HL3B, tests HL3B-1 to 8; HL4-4 only rehearses that code. HL4 now has its own test table. |
| P1-F2 linked account not shut out | R12. DESIGN, Account, folders and who acts. Kit lane HLM sets the entries, M0 probes them, HL3B-15 refuses a start while a closed place is reachable. |
| P1-F3 no lane for the Hermes setup | HL3B: `profile.py` with instruction, access list and runtime copy (HL3B-9 to 12). DESIGN names how code, Python, Hermes and model reach the account: copies in `runtime/` with a manifest. A checkout with venv alone would not do, because its base Python lies on the closed drive. |
| P1-F4 reply side, deadline, link error | DESIGN, Answer handling: four outcomes. `reply.py` in HL3 (HL3-14, 15), time limit HL3-9, link errors HL3-7 and 8, contract oracle HL0-3 and 4. |
| P1-F5 end of the server, one session per question | DESIGN, One session per question. Differs: an exclusively created `server.json` with process ID and start time and a wait on that process, instead of a named mutex. It also notices a crash, needs no Windows call in the server and refuses the second start by itself. The model server stays up between questions, so the model is not loaded for each. |
| P1-F6 cheap stop too late | M0 with the kit lane HLM as first deliverable. The real Windows readers moved to HL4, which is last anyway. The probe whether Hermes starts a new server per question is in M1, not M0: it needs the runtime copy, and the design no longer depends on the answer, because each question gets its own Job. |
| P1-F7 checks without a test | HL3B-11, 13, 14 and 15, HL3-4 and 5, HL4-1 for the real readers; M1 runs them all under the linked account. Restore points and other values that need elevation come from the host receipt of the administrator session. |
| P1-F8 who acts | DESIGN, table "Who"; PLAN, Runs on the PC, including `heavy.lock`. |
| P1-F9, AG-F6 request not answerable alone | `_pkg/briefs/w9-hermes-exporter.request.md` rewritten: format, allowlist, open points, seeded faults, flag `synthetic: false`, 16 MiB, delivery folder. No reference to a plan file. |
| P1-F10 constants and blocks | DESIGN, table of limits. The constants are in product code, HL2-8 and HL3-9 compare them with the contract. The rows of HL0, HL2, HL3 and HL3B name the contract file and its symbols. The "generated handoff" sentence is gone. |
| AG-F2 decisions Q2, Q4, Q5 not in the plan | DESIGN (limits, one session per question) and PLAN, HL4 row Start. The sentence that made HL4 wait for all lanes is gone. |
| AG-F3 allowlist is not exact | DESIGN, Export and admission 4; HL2, Repository limits; HL2-5 names all cases. |
| AG-F4 stale HL3 text, host tests, `cwd` | HL3 covers the three guard decisions only; the control record and the server's exit are in HL2 (HL2-6, 13, 14). Host tests HL3B-11 and 14. `cwd` in HL3, Repository limits, and HL3-1, 2. |
| AG-F5 wheel probe | HL0-1: one flat file and a nested folder with `.py` and `.ps1`. Tried on an invented tree: present without the exclusion, absent with it. |

Follow-ups taken: the guard's expected rule is compared with the setup script (HL3-12); `test_guard_cases_cover_every_check` is dropped; HL3 is split; `test_g1.py` is in the HL3 and HL3B test paths; refusal text also in the content (HL2-17); the index is built at the first search because of the discovery deadline. Not taken: a source distribution would still carry the link files. The repository is public anyway.

**Completeness.** REQUIREMENTS now has 46 numbered pass clauses. The lane tables (clause, design element, test, oracle) hold 66 tests in six lanes and 10 seeded faults for the maintainer. The coverage index in PLAN is generated from them. The generator stops at a clause without proof and at a test with an unknown clause; it passed. It proves that every clause has an entry, not that each oracle is strong enough.

### Lanes and questions

Replaced by [Fix round 2](#fix-round-2-2026-12-30) and [PLAN](PLAN.md). The two rechecks quote the earlier text.

### Not checked

- No test, lane, launch command or `LANE_CHECK_ONLY=1` was run. The trials were: block builder, `read_owned`, `review_scope`, `lane_ready.py` on a temporary copy, and the wheel build of an invented tree.
- Nothing was measured on the linked account. Open until M0: loopback under the rule, reading rule and firewall state without elevation, the time for that, starting a program as the account from the administrator session, and the time to write the deny entry over a data drive.
- That a copied Python runs from `runtime/` for another account, and how large the copy is.
- Hermes was not started. That its one-shot call reads the question and ends as described rests on the trial record.
- Whether 16 MiB fits the 10-second discovery deadline. M1 measures it.
- The exporter's repository was not opened, and the request was not sent.
- The copy of this plan under `cognia/ops/lead/` is older; the lead refreshes it.

## Decisions of the three scoring rounds (moved from PLAN)

The reduced scope passed round 3 with 96, after 81 and 89. Lane numbers in rounds 1 and 2 are the old ones, and places are those of that time.

| Finding | Decision | Where |
|---|---|---|
| Round 1.1 Windows runtime containment | Job and ACLs retained in round 2 | DESIGN locked profile, PLAN Q3 and lane 3, R8 |
| Round 1.2 Paging and host retention | Applied | ANALYSIS copies, DESIGN storage, PLAN gate, R7 |
| Round 1.3 Blank spans and compiler ports | Applied | ANALYSIS search path, DESIGN two tools, PLAN lane 2, R5 |
| Round 1.4 Two-tool prompt injection | Applied | DESIGN answer handling, PLAN lane 4, R8 |
| Round 1.5 Negative controls | Applied | PLAN lanes 0–4 |
| Round 1.6 Owned paths | Applied | PLAN lanes 0–4 |
| Round 2.1 firewall and system DNS | One built-in rule and direct probes. System DNS risk goes to the owner. | DESIGN network, PLAN lane 3 and gate, R8 |
| Round 2.2 rule reads and tool path | Lane 3 qualifies standard-account reads. The MCP server checks before releasing results. | DESIGN result check, PLAN lane 3, R8 |
| Round 3.1 firewall switched off with the rule still present | Applied | DESIGN result check, PLAN HL3, R8 |
| Round 3.2 owner of the guard hook | Applied. HL2 exposes it, HL3 supplies the checks, HL4 wires them because of the import rules | DESIGN result check, PLAN HL2 to HL4 |
| Round 3.3 link to the score folder | Applied, plain text | This table |
| Release while link code is merged | Lead decision: merge before the first release. A release candidate built after HL2 or HL3 gets the release checks again, because `canon_snapshot.py` and `_windows_job.py` ship | R11 |
| Drift check 2026-12-30 | File lists, test order, wheel exclusion, reuse of the Job code | PLAN lanes, DESIGN export 5 and processes, ANALYSIS |

## Fix round 2 (2026-12-30)

Input: `REVIEW-P2.md` (81/100, N1 to N9, three earlier findings partly closed) and `review-ag2/REVIEW.md` (92/100, F1 to F4). Written from the files by a second preparer. All findings are accepted; two parts are solved differently and one proposed cut is taken only in part, with the reason in the row. Base `932e4ed`.

### Findings

| Finding | Change |
|---|---|
| P2-N1 kit not writable from its block; P1-F6 partly | New section DESIGN, Setup kit: parameters, order, readings, verdict codes, receipt. It is in every block. The outside target is the PC's own router by default, where an active refusal also counts as reached, so no address has to be asked for and nothing leaves the home network. Canary files lie only in folders the kit makes. |
| P2-N2 administrator code never exercised | One action table and one loop with the executing function, elevation and look-up as arguments; `kit.ps1` holds them. HLM-1 checks every command text against the commands and parameters of Windows, HLM-2 injects "not elevated", HLM-3 compares recorder and printed texts with a failure at each action, an existing account and a foreign one. HLM-8 sets the five access lists for real on a temporary folder. |
| P2-N3, AG2-F1 access lists lost | DESIGN, Replacement 2 and 3: purge empties `export/` and `work/` and keeps the folders; install writes new files into `export/`, with no staging folder and no rename. HL3B-4 compares the access lists before and after, HL3B-6 requires empty folders. |
| P2-N4, AG2-F4 formats without definition; P1-F5 partly | DESIGN, Shared files and codes: every file with fields, writer and reader, all codes, exit codes. HL0 repeats them as data. The server learns the session folder from `work/session.json`, which is also the marker, so nothing has to pass through Hermes. HL3B-14 reads a receipt written by the kit's own function. |
| P2-N5 real Hermes interface; P1-F3 partly | DESIGN, Hermes interface: settings, command, instruction, output lines, environment and runtime layout, taken from the trial. Solved differently: no extra Hermes call in M0. Run H0 needs neither owner nor model, uses the trial's runner and a copy of its Python, and can run at once. |
| P2-N6 M2 without cases and runner | HL4 owns `cases.py` (candidate folders for M1 and M2), `trial.py` (runs them under the linked account) and `hermes_link_endpoint.py` (stand-in for the model). The lead tool in `run/` is dropped. `prepare` prints the owner's command. HL4-7 proves that each case can fail. |
| P2-N7, AG2-F3 weak oracles | HL4-1 requires the real value, found another way by the test. DESIGN, Outside writes, names the places; HL4-6 follows. HL2-18 is dropped. |
| P2-N8 order | The table in PLAN, Ordered lanes, is the only statement. The clause in DESIGN is gone, and HL2 is launched after `hermes-contract` alone. |
| P2-N9 owner's part | Q7 (location, backup), Q5 with the access data of inheriting files, the three commands in PLAN, Runs on the PC. No question for a probe address, see N1. New Q8, see the contract check. |
| AG2-F2 order in the kit | DESIGN, Setup kit: account, link root, canary, probe, rule, deny, probe, receipt. The receipt comes after the second probe, because it holds the verdict. Undo covers only what changes something. It refuses while a process of the account runs; an enabled record alone does not stop it, because the undo removes the whole link. |
| AG2-F4 base in the Ready lines | Below, `932e4ed`. |

Follow-ups taken: folders with their own access list are listed and probed (P2); one M1 check whether the operator can tell a live from a dead process of the other account, and an unreadable one counts as live (P2); half-written `server.json` (HL3-8, AG2); a planted change in HL2-11 (AG2). Not taken: a deny entry on the system drive outside user profiles. `-ClosedPlace` probes a place there and gives `STOP`.

### Cut

| Cut | Why it is safe |
|---|---|
| Digest manifest of `runtime/` | Both reviewers: R8c asks for the profile digest, R12a for read-only access. HL3B-12 now checks only what the copy leaves out. Not taken: leaving the model outside `runtime/`. It would need a hole in the closed drive; there is one copy inside the link root. |
| HL2-18 and `test_g1.py` as an owned file | HL0-5, HL2-1, HL2-5 and HL4-5 prove R4a. The lane still runs `test_g1.py`. |
| Step 5, Evidence, in DESIGN | No clause asked for it; HL3B-4, HL4-4 and M1 make the checks. |
| Staging folder and rename at install | The link is closed until Publish, so a half copy is never served. |
| Table Failure behavior in DESIGN | Each row stood elsewhere: Export 2, Result check, Replacement, outcome table. |
| Exporter points in PLAN | They stand once, in the request. |
| Tool in `run/`, separate observer file | Now `trial.py`, reviewed with HL4. |
| Review record in PLAN | Moved to this file. |

### Contract check of the additions

Each shared thing against: defined once, one writing lane, reader named, block sufficient, owner step testable.

| Found in the plan or in my own additions | Repair |
|---|---|
| Hermes reads its settings from its writable home, so a locked `profile/` alone does not lock them | The guard compares the copy in the session's home too (R8c, HL3-11) |
| The guard must know the approved listener | `model_pid` in `session.json`; the port is fixed in the profile |
| The candidate folder joins request, HL0, HL3B and HL4 | Same three file names and field names everywhere; request section 3 says so |
| The profile digest is computed in HL3 and HL3B | Rule in DESIGN, `profile_digest` in the contract, both compared with it |
| `PYTHONPATH` of Hermes would reach the MCP server | Emptied in its settings entry |
| A test of the real `-Plan` would print names of folders on this PC | Tests give invented drives and places |
| Timings for M1 had no writer | Fields in `evidence.jsonl` and `results.jsonl` |
| R7b refuses a start with hibernation or restore points on, and nobody asked the owner | Q8; the kit prints receipt values that would refuse |
| The cases would hold a withdrawn phrase after a replacement | They lie in `work/` and go with the purge |
| Injection cases stood outside the HL4 section, so not in its block | Moved into it |

A script found no code, contract symbol or shared path in PLAN that DESIGN or the HL0 row does not define. Reading, not a test, is the basis for the rest.

**Coverage.** Index regenerated from the lane tables and runs with the same two stop rules: 46 clauses, 66 tests in six lanes, 10 seeded faults, 5 runs. It passed.

**Sizes** in bytes, before and after: PLAN 38,354 and 38,352, DESIGN 15,130 and 25,357. DESIGN grew by the formats, the kit and the Hermes interface that the rechecks asked for.

**Overlap.** `grep -h '^Owned:' _pkg/briefs/w9-*.block.txt | sort | uniq -d` prints nothing for 41 lines. So no two lanes share a file, parallel or not. The previews were made with the code of `lane_block.py`, with `w9-` in the file name.

### Lanes

| Lane | Suffix | Owned files | Kind of work |
|---|---|---|---|
| HLM | `hermes-kit` | 5 (new) | PowerShell for the owner, needs careful review |
| HL0 | `hermes-contract` | 5 (`pyproject.toml` exists) | Tests, one build setting |
| HL1 | none | the maintainer's | Outside Cognia |
| HL2 | `hermes-reader` | 8 (2 exist) | Product code, core |
| HL3 | `hermes-launcher` | 8 (1 exists) | Product code, Windows processes |
| HL3B | `hermes-workspace` | 6 (new) | Product code, files and profile |
| HL4 | `hermes-wiring` | 9 (new) | Product code, integration tests, cases |

The order stands in PLAN, Ordered lanes. HLM and HL0: see [After the delta look](#after-the-delta-look). Ready lines of the later lanes, each at the start of a line in `PLAN.md`, with the score of the next check. The base is `dev` after the named merges.

```text
Ready HL2: score SCORE, base <dev>, carried hermes-contract
Ready HL3: score SCORE, base <dev>, carried hermes-contract hermes-kit
Ready HL3B: score SCORE, base <dev>, carried hermes-contract hermes-kit
Ready HL4: score SCORE, base <dev>, carried hermes-reader hermes-launcher hermes-workspace
```

From Git Bash in the workspace folder. `LANE_CHECK_ONLY=1` in front checks and starts nothing. The first two commands can wait side by side.

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "hermes-contract" <<'S'
HL2|hermes-reader|auto|2|tests/retrieval/test_canon_snapshot.py tests/retrieval/test_hermes_link_spans.py tests/application/test_hermes_link.py tests/mcp/test_hermes_link.py tests/qualification/test_g1.py|feat: read-only snapshot link with two tools (invented text only)
S
```

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "hermes-contract hermes-kit" <<'S'
HL3|hermes-launcher|auto|2|tests/system/test_hermes_link_launcher.py tests/system/test_hermes_link_guard.py tests/system/test_hermes_link_reply.py tests/lab/engines/test_windows_job.py tests/lab/engines/test_engines.py tests/qualification/test_g1.py|feat: contained launcher, guard and reply check for the Hermes link
HL3B|hermes-workspace|auto|2|tests/system/test_hermes_link_lifecycle.py tests/system/test_hermes_link_profile.py tests/system/test_hermes_link_host_checks.py tests/qualification/test_g1.py|feat: replacement, locked profile and host checks for the Hermes link
S
```

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "hermes-reader hermes-launcher hermes-workspace" <<'S'
HL4|hermes-wiring|auto|2|tests/integration/test_hermes_link.py tests/system/test_hermes_link_readers.py tests/qualification/test_g1.py|feat: wire the Hermes link, its Windows readers and the trial cases
S
```

`lane_go.sh` merges by itself after fresh approvals. If a session agent writes both phases, it leaves the edits uncommitted, or the lane tools cannot resume from green.

### Questions for the owner

Replaced by [Fix round 3](#fix-round-3-2026-12-30).

### Not checked

- No product test, lane, launch command, `LANE_CHECK_ONLY=1` or `lane_ready.py` was run. Only the block code, the coverage script and a look-up of five Windows PowerShell commands ran.
- Nothing was tried on accounts, access lists, firewall or a copied Python. That a blocked connection shows as blocked or silent, that a program can be started as the account from the administrator session, and that the account's programs work below a closed drive root, rest on knowledge of Windows; M0 shows them.
- Hermes was not started, and the log that H0 reads lies in a private folder and was not opened. An `env` entry with an empty `PYTHONPATH` and a new home per question are untried.
- The present state of hibernation, restore points, backups and the size of the model copy on this PC.
- Whether 16 MiB fits the 10-second discovery deadline. M1 measures it.
- The exporter's repository was not opened, and the request was not sent.
- The copy of this plan under `cognia/ops/lead/` is older; the lead refreshes it.

## Fix round 3 (2026-12-30)

Input: `REVIEW-P3.md` (83/100, F1 to F8, three earlier findings partly closed) and the lead's decisions on Q8, the owner's gate and the later lanes. Written from the files by a third preparer. No finding is refused; F1 and F4 are solved differently in one part each. Base `932e4ed`.

### Findings

| Finding | Change |
|---|---|
| P3-F1 private temporary folders | DESIGN, Private folders: the launcher resets the access lists of the folders in `work/` after each question and as the first act of every start. HL3-16, M1. Tried with Python 3.12.16 on an invented folder in one account: a `0o700` folder inherits nothing, and after `icacls /reset /T` all its entries are inherited. Differs: the extra start after a forced exit is needed only if the purge ends with `NOT_PURGED` (Replacement 1), because folders of finished questions are already freed. |
| P3-F2 no source for Hermes' packages | DESIGN, `prepare` row (`hermes_packages`) and Runtime: both target places, and no editable or direct-URL distribution. From Cognia's environment only what `cognia` requires, without extras: 38 packages, about 92 MB by their metadata, instead of 4.4 GB. HL3B-12. Size in Q7. |
| P3-F3 Q8 and the start rule | DESIGN, new section Storage: the five settings refuse a start only for real text and are otherwise reported. New record field `real`; Publish sets it to true unless `--invented` is given. R7b, HL3B-14, HL3-10. Q8 is gone. The side effects and the way back (the reported state) are named. |
| P3-F4 host readings undefined | DESIGN, Storage: per code the place, the good value, who changes it. For dumps the switch of the linked account counts; machine-wide `LocalDumps` is disclosed at the gate. Differs: no list of repository, sync and backup roots. A `.git` in the root or a parent refuses (HL3B-13); sync and backup rest on the owner's word at the gate. |
| P3-F5 outside-write check blind | DESIGN, Outside writes: Windows temp is named as not covered and disclosed at the gate. The self-check must find planted files in three places, and a place that cannot be listed fails. HL4-6. |
| P3-F6 model readiness | DESIGN, Ready model: listener, `GET /health`, 180 s, code `MODEL_NOT_READY`. HL3-17; the stand-in endpoint serves the route. |
| P3-F7 half-done kit action | DESIGN, Setup kit: the undo of the failed action runs too, every undo can run on nothing, account mark and root access list are set in the creating call, a bad `probe-before` stops before `rule`. HLM-3, HLM-6. |
| P3-F8, P2-N7, AG2-F3 weak oracles | HL4-1 reads an existing built-in rule. H0 makes two calls with two new homes and requires every module below the scratch folder. HL3B-13 as under F4, Windows temp as under F5. HL4-7 also fails on a read of the unrelated entry. |
| P1-F3 Hermes setup without a lane | Closed with P3-F2. |

Follow-ups taken: `OUTSIDE_BEFORE` alone is a lost measurement, not the plan's stop (M0); working folder of the probe; a second `prepare` empties `runtime/` except `kit/`. Not taken: Python under the account in M0, because it would tie the kit to the runtime copy; typing the password twice, because comparing needs plain text, which HLM-4 forbids.

Found in my own check of the HLM block and repaired in DESIGN, Setup kit: the shape of the `-Plan` output, the file in which the probe returns its readings, and the form of `-ProbeV4` were not defined.

### Moved to the owner's gate

Hibernation, restore points, search indexing, the error-report switch, and the exclusion from backup and sync (`-BackupExcluded`, before in the M0 command and in Q7). All stand in DESIGN, Storage; PLAN, Owner gate 3, asks for them. The deny entry on data drives stays before M0, because the new account can otherwise write there during the trial.

### Checks

- **Sizes** in bytes, before and after: REQUIREMENTS 6,739 and 6,849; ANALYSIS 7,472 and 7,487; DESIGN 25,357 and 29,353; PLAN 38,352 and 40,650. The plan grew by about 6 kB, although the repeated exporter points, DNS and pagefile remarks and Q8 were cut. The growth is the settings table, the runtime rule and two tests.
- **Coverage.** Index regenerated with the same stop rules, passed: 46 clauses, 68 tests in six lanes, 10 seeded faults, 5 runs.
- **Overlap.** `grep -h '^Owned:' _pkg/briefs/w9-*.block.txt | sort | uniq -d` prints nothing for 41 lines. No lane shares a file with another.
- **Blocks.** All six regenerated with the code of `lane_block.py`; each holds the present REQUIREMENTS and DESIGN. The request to the maintainer needed no change.
- No drive path stands in the `.md` files of this folder (searched by pattern).

### Launch of HLM and HL0

Replaced by [After the delta look](#after-the-delta-look).

### Questions for the owner

Full text in PLAN, Owner questions. No lane waits for an answer.

- **Q3.** One administrator session with the setup kit, and when? Recommended: yes, as soon as HLM is merged.
- **Q5.** Close whole data drives for the linked account? Recommended: yes.
- **Q6.** Start the runs under the linked account and type the password, five times, once more only if a purge asks for it? Recommended: yes.
- **Q7.** A new folder `hermes-link` at the top of drive D as link root? Recommended: yes.

Q1, Q2 and Q4 stay for the gate. Q8 is withdrawn.

### Not checked

- No product test, lane, launch command, `LANE_CHECK_ONLY=1` or `lane_ready.py` was run.
- The access-list reset across two accounts, and which private folders Hermes makes.
- The size of Hermes' packages and of the model, whether a copied Hermes runs, and whether its packages contain an editable install. The Hermes installation was not opened.
- That the 38 packages are enough for the link code: taken from metadata, not from an import.
- The restore-point key needs administrator rights, so its content was not read. That the linked account can read the search rules and the hibernation value is an assumption; both were readable in the normal account. The meaning of `LocalDumps`, the error-report switch and System Protection rests on knowledge of Windows.
- That the linked account may create files in or below all three planted places.
- The copy of this plan under `cognia/ops/lead/` is older; the lead refreshes it.

## After the delta look

Input: `REVIEW-P3.md`, "Delta look (2026-12-30)": approve, 93/100, HLM 93, HL0 87 until D1 is looked at. All in `PLAN.md`; DESIGN and REQUIREMENTS are unchanged.

| Finding | Change |
|---|---|
| D1 contract incomplete | Lane HL0, Contract symbols: new data `QUERIES` and `REPLY_CASES`, the lines export A must hold, allowlists for `local`. HL0-4 and HL0-5 check them. HL2-3, HL2-4, HL3-14 and the seams of HL2 and HL3 name the symbols. |
| D2 kit gaps | Lane HLM, new row "Added by the review (D2)" with three items; HLM-1, HLM-3 and HLM-6 assert them. |
| D3 forced exit, `icacls /L` | Ordered lanes: named item of the check of HL3 before its Ready line. The two sentences in DESIGN stay as they are until then. |

**Checks.** No clause or test was added, and the coverage index still equals the tables (46 clauses, 68 tests), so it was not rewritten. All six `w9-` blocks were regenerated. `grep -h '^Owned:' _pkg/briefs/w9-*.block.txt | sort | uniq -d` prints nothing for 41 lines. `lane_ready.py`, which only reads, gives `READY HLM: score 93, base 932e4ed, 5 owned files unchanged` and for HL0 `NOT_READY`, no Ready line.

**Ready lines** stand in PLAN, Ordered lanes. The tool accepts only digits as score, so `score OPEN` for HL0 counts as no line and stops the launch. The lead replaces `OPEN` after the look at D1.

**Launch**, from Git Bash in the workspace folder. The two lanes have separate commands, because one that is not ready stops the whole list; they can run side by side. `LANE_CHECK_ONLY=1` in front starts nothing, but writes the lane's `w8-` block.

Now:

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "" <<'S'
HLM|hermes-kit|auto|2|tests/system/test_hermes_link_kit.py|feat: setup and measurement kit for the Hermes link account
S
```

After the score of HL0 is filled in:

```sh
LANE_FULL=1 bash _pkg/tools/lane_after.sh hermes-link "" <<'S'
HL0|hermes-contract|auto|2|tests/integration/test_hermes_link_contract.py|test: contract, oracle and wheel exclusion for the Hermes link
S
```

Not checked: the launch commands, `LANE_CHECK_ONLY=1`, and any test.

## Kit design revision (2026-12-30)

**Replaced by [Kit scope decision](#kit-scope-decision-2026-12-30): the trial has no kit; the text this section describes is in the [archive](archive/KIT-2026-12-30.md).**

Input: the four review rounds of `rev-hermes-kit` (astra1 76, 79, 81, 85; astra2 96, 98, 98, 98), the writers' record with its audit, and the code on `lane/hermes-kit` (`a23e05f`). The revision is not scored. It replaces the kit part of the earlier sections; the questions below replace all earlier lists.

### Cause

The kit had no record of what it made and no single way to read Windows. Each of seven undo texts decided for itself, from the present system, what "ours" means (a name, a mark, an access list, a SID somewhere in a text), and each guess was wrong in another case. Each of about 60 readings had its own comparison, with PowerShell's own rules for lists, null, Booleans and rounding. So every step was a separate place to be wrong, and a fix closed one place. The registry record of round 3 was the right start, but it held parameters, not the things made, and the guesses stayed beside it. Command texts put together from strings made all of this harder to read and test.

### Model in short

1. **Manifest.** One list of the things made. Each is noted before the change and again with its identity after it (SID, or volume and file ID).
2. **One reading per kind of thing** (six kinds), with four results. It is used before making, after making, before removing and after removing. Undo acts only on `OURS` and strikes only `ABSENT`. `DONE` means an empty list.
3. **One table of expected words and one comparison** for the verdict.
4. **One full form of the rule**, used by undo and probe, that notices properties nobody thought of.

**Place of the manifest: the registry key** the writers chose, now with this content. Reason: a key there can be written only by administrators without setting a list, it is on no data drive, and it leaves no folder behind. A file would need a folder with its own list, which would be one more item to make and undo. The owner sees each item as `gone` or `LEFT` with the reason.

**No longer needed:** action texts built from strings, with the quoting, `<SID>` filling, session module and text runner for them; `do` and `undo` in the plan; undo by access-list comparison for the link root; own undo of receipt and kit copy (they go with their folder); `-LinkRoot`, `-Account` and `-DataDrive` at `-Undo` and their comparison; the search for left-over parts without a record; the process list by user name; exceptions for alternatives, `NONE` and number types in the verdict.

### Every finding against the model

A1 and A2 are the two reviewers, the number is the round. "Cannot occur" always means: by the design as written; the named test proves the code.

| Finding | Under the model |
|---|---|
| A1-1 undo deletes a folder that has an entry for the SID | Cannot occur: only a recorded file ID is ours. HLM-9 |
| A1-1 canary folder empty, or `canary.txt` a folder; later ones skipped | Cannot occur: folder and file are items with IDs, one failure does not stop the next. HLM-9 |
| A1-1, A1-2 write probe depends on the right to delete | Refuted by measurement twice and accepted by A2-2 and by A1-3. Stays as it is. HLM-7 keeps the five folders |
| A1-1 group member by name | Still needs a test: the created principal is passed (HLM-3, fake) |
| A1-1 restore reading: a match hides a missing one | Still needs HLM-6 |
| A1-1, A2-1 Boolean seconds | Cannot occur: the verdict gets no numbers. HLM-6 |
| A1-1, A2-2, A2-3, A2-4 rule read never seen to succeed | Reading: HLM-5. Under the linked account: M0 |
| A2-1 to A2-4 pyright not run | Not a matter of the design. Lead, at the merge |
| A2-1 bare `powershell.exe` | Still needs HLM-7 or a look; full path in both starts |
| A1-2 foreign content under an expected folder name | Cannot occur: each folder has its own ID, and the root goes only when empty. HLM-9 |
| A1-2 kept root loses the SID | Cannot occur: the account goes only when no other item is left, and the SID is in the manifest. HLM-3 |
| A1-2 probe failure shows a path | Still needs HLM-7 |
| A1-3 drive away, account removed | Cannot occur: such an item is `UNREADABLE` and stays in the list. HLM-9 |
| A1-3 rule widened to a second account is deleted | Cannot occur: not the full form, so `OTHER`. HLM-5, HLM-9 |
| A1-3 narrowed rule reads `EQUAL` | Cannot occur: every property with a value must be known. HLM-5 |
| A1-3 list as a reading passes | Cannot occur: one comparison, one text. HLM-6 |
| A1-3 rounding | Cannot occur in the verdict; in the reading it needs the fake clock of HLM-7 |
| A1-4 link root on a mounted volume; receipt deleted through another path | Cannot occur: a mount point or redirection above the root is refused (HLM-2), the item has its volume and ID, and the receipt has no undo of its own |
| A1-4 renamed account survives; profile of a deleted account survives | Cannot occur: both are found by SID and are separate items. Beyond the finding, the account is disabled before a restriction goes. HLM-9 |
| A1-4 rule equal but not enforced | Cannot occur: the enforcement state is part of the form. HLM-5, M0. The proposed "enforced" alone would have been wrong, see Facts |
| A1-4 malformed restore entry gives true | Still needs HLM-6 |
| A1-4 design does not name the record | Done |
| Writers: SID not filled into the rule; `null` becomes `{}` | No filling of texts any more; the first would show in HLM-5, the second in HLM-10 and HL3B-14 |
| Writers: look-up picks up a variable of the loop | Functions with parameters instead of text blocks. HLM-3 |
| Writers: other `-LinkRoot` or fewer drives at `-Undo` | Cannot occur: there are no such parameters |
| Writers: words before a failure lost | Each item reports for itself |
| Writers' audit: error read as "nothing there" | Cannot occur in the undo: only the not-found answers count as `ABSENT`. For drives and folders at `-Plan`: HLM-1 |
| Writers' audit: exit code of `icacls`; number of probe outputs; old `probe.json` | `icacls` is judged by reading again (HLM-9); two outputs count as none (HLM-6); the kit deletes the file and stops if it cannot |
| Writers: `icacls` cut off while it passes entries down | Item stays open, so the undo sets and removes the entry again. HLM-3; one subfolder at M0 |
| Writers: `-Apply` cut off between two steps | Cannot lose anything: noted before made. HLM-3 cuts at every point |

### Open points decided

| Point | Decision and reason |
|---|---|
| Folders with their own access list | They get an entry too, as further items of the same kind. No new mechanism, and no named exception for the recycle bin. Not looked for below the second level; the gate says so |
| FAT drive | Always a closed place, no entry, and only `MISSING` is good. The default drive list then works on this PC. If the account can see the drive, M0 says `STOP CLOSED_PLACE` |
| Loopback | The rule leaves loopback out by its address ranges. It then says what R8a says, and no variant is needed |
| Name and user form | `RULE` in the contract, new small lane HL0B |
| Record of the parameters | The manifest; `-Undo` needs no parameter |
| Folders the administrator cannot list | Named by `-Plan` and `-Apply`, probed themselves, without effect on the verdict. A stop would hit every Windows drive, because of `System Volume Information` |
| Cut between two steps | Closed by the order of the notes |

**Facts read on this PC**, without administrator rights: `fsutil` finds a folder by volume and file ID also after a rename, says error 87 after its deletion and error 3 for an unknown volume; a new folder of the same name has another ID; drive roots share one ID, so the volume is compared as well. Another program here has a block rule for any protocol and one user with exactly the four ranges of DESIGN. Windows gives it `PrimaryStatus` `OK` and `EnforcementStatus` `ProfileInactive, Enforced`. The recycle bin of drive D lets every user list it. The FAT drive is a cloud drive. The key for the manifest does not exist, so no setup is here.

### Remains for M0

Making and removing account, profile, rule and entries for real; writing the registry key as administrator; that the account reads the rule in force as `EQUAL` within 5 seconds and reaches loopback; that a profile unloads within 30 seconds; time to pass the entry down a whole drive and one subfolder after the undo; the recycle bin with an entry on it; whether the account sees the FAT drive; whether Windows leaves rules of its own for the account behind. A changed filter in the real rule is not tried at M0: it would need more administrator steps and HLM-5 shows it with the types of Windows.

### Questions for the owner

Before M0:

- **Q3.** One administrator session with the kit: set up, undo, set up again (two password entries), and when? Recommended: yes, as soon as HLM is merged.
- **Q5.** Close whole data drives for the linked account, with an entry also on folders with an access list of their own, the recycle bin included? Recommended: yes.
- **Q6.** Start the later runs under the linked account and type the password, five times, once more only if a purge asks for it? Recommended: yes.
- **Q7.** A new folder `hermes-link` at the top of drive D as link root? Recommended: yes.

At the gate:

- **Q1.** Which small first batch and local recipient? Recommended: a small explicit allowlist, then the full snapshot, decided together.
- **Q2.** Which withdrawal operator and recovery procedure? Recommended: one named operator and the steps of DESIGN, Replacement.
- **Q4.** Export and connection under the two-step rollout? Recommended: two separate grants.

### Rework of the lane

One writer, one pass, in place on `lane/hermes-kit`, on top of the present commits. First the lead builds the block again (`w8-HLM.block.txt`), because it holds the old DESIGN and PLAN. The writer reads the block and this section, not the old reviews.

| Part of the code | What happens |
|---|---|
| `kit.ps1`: `Resolve-KitPath`, `Split-KitPath`, `Resolve-KitTarget`, `Get-KitClosedPlace`, `Test-KitOwnList`, `Get-KitAccessList` with the rights tables, `ConvertTo-KitJson`, `Get-KitDataDrive`, `Test-KitThere`, `Get-KitVolume` | Stay. Drives also give their format; `Assert-KitDrive` goes |
| Restore-point functions | Stay; entries must be texts |
| `Get-KitRecord`, `Assert-KitRecord` | Replaced by read, check and write of the manifest |
| `Get-KitPlan`, `Get-KitFolderText`, `Get-KitProbeText` | Replaced: a table of actions and items as data, and make, read and remove for each of the six kinds |
| `Get-KitVerdict`, `Get-KitOpenPlace`, `Test-KitWord` | Replaced by the table and one comparison |
| `Invoke-KitLoop`, `Invoke-KitUndo` | Replaced by the loops of DESIGN |
| `Get-KitState`, `Invoke-KitText`, `New-KitSession`, `Clear-KitSession`, `ConvertTo-KitLiteral` | Go |
| `probe.ps1` | Address, folder and firewall readings, the write probe and the fixed failure line stay; flat output with the new words. `Read-Rule` moves to `kit.ps1` as the full form |
| `setup.ps1` | Shorter; `-Undo` alone |
| Tests | Set-up helpers, unlock fixture, HLM-4, HLM-7 and HLM-8 stay for the most part. HLM-1, 2, 3, 5 and 6 are rewritten, HLM-9 and 10 are new. The single tests of rounds 2 and 3 become cases of HLM-9 and are deleted |

- Order: write the tests first and show them red against the present code with the causes in PLAN; then the code. HLM-4 and HLM-8 are controls.
- The three scripts should end clearly shorter than now (892 lines). If not, say why.
- For the full form, `CimInstanceProperties` of rule and filters gives all properties. Take the values for "not narrowed" from a reading of an existing rule of the same shape on this PC, and list the names that are no condition with one reason each.
- No fix outside the design. A case the design does not decide comes back to the lead as a question.

**Told to both reviewers** (`REV_SCOPE_NOTE`): "The design of the kit was revised after round 4. Review the whole kit once against DESIGN, Setup kit, and PLAN, HLM-1 to HLM-10, not against the earlier rounds. The table in STEP9-PREP, Kit design revision, says how each earlier finding is met. A finding in the code names the rule of the design that is broken. A case the design does not cover is a finding against the design, reported as a follow-up unless it is a realistic path to a false PASS, a false DONE, or the loss of something the kit did not make. Out of scope: hostile administrators and malware, power loss, and what stands under Remains for M0. The write probe with delete-on-close is settled by measurement (HLM-7)."

**Ready lines** for PLAN, Ordered lanes, each at the start of a line, after the score of this revision:

```text
Ready HLM: score SCORE, base 2e14ca6, carried
Ready HL0B: score SCORE, base 2e14ca6, carried hermes-contract
```

HL3 then carries `hermes-rule-contract hermes-kit` (suffix proposed for HL0B: `hermes-rule-contract`), in place of `hermes-contract hermes-kit` above. The launch list of HL3 and HL3B splits, because HL3B does not wait for HL0B.

### Checks

- Coverage index generated again from the tables with the two stop rules: 46 clauses, 71 tests in seven lanes, 10 seeded faults, 5 runs. The same script gives the old index for all unchanged clauses.
- Owned files, from the `Owned` rows in PLAN: 41 files; the only ones named twice are the two of the contract, by HL0 (merged) and HL0B. HLM keeps its five and shares none.
- Sizes in bytes, before and after: REQUIREMENTS 6,849 and 6,975; DESIGN 29,353 and 35,637; PLAN 42,768 and 47,311. DESIGN grew by the manifest, the kinds and the rule's form.
- No drive root or host path stands in the three plan files.

### Not checked

- No test, script of the kit, lane tool or block builder was run. No setting of this PC was changed; two empty folders for the `fsutil` readings were made in this folder and deleted. The block for HLM is still the old one.
- Everything under Remains for M0. That a loaded profile shows a running program of the account, and that the loopback ranges let loopback through, rest on knowledge of Windows and on the other program's rule.
- That `fsutil` gives the number 87 in other display languages; HLM-9 runs it for real on this PC only. A different answer reads `UNREADABLE`, the safe side.
- The copy of this plan under `cognia/ops/lead/` is older; the lead refreshes it.

## Kit scope decision (2026-12-30)

**Changed by the [scope fix round](#scope-fix-round-2026-12-30): the kit stays withdrawn, but Hermes and a model run only inside Windows Sandbox, not in the normal account; the full text of this section as it was reviewed is in the [archive](archive/NORMAL-ACCOUNT-2026-12-30.md).**

What stays: the administrator kit (account, firewall rule, entries on whole drives, password) is withdrawn. Its undo could not be proved, four rounds did not converge, and the trial needs none of it. Nothing of `lane/hermes-kit` is merged. Keep the commit `a23e05f` reachable under a branch or tag until the boundary for real text is decided; the lead closes the lane and removes the worktree by the usual checks. The lead's earlier yes to closing whole data drives stays taken back.

What of the kit's review is really closed, corrected after the check of this section:

| Finding of `review-kit/REVIEW.md` | Now |
|---|---|
| F1 state record | The registry record is gone. The link still has a record, a marker and recovery: Replacement, HL3B-3, HL3B-7 |
| F2 ownership | Canaries and separately owned setup files are gone. Ownership of the two roots, foreign content and interrupted deletion remain: DESIGN, Roots; HL3B-13, HL3B-16, HL5-7 |
| F3 propagated entries | Gone: no access list is changed |
| F4 account, profile, processes | Account and profile are gone. That the processes are gone before files are deleted remains: HL3-4, HL3B-3, HL5-9, M1 |
| F5 two-level sample cannot prove R12a | The trial claims only the checks it names (R12a, trial column). **Open for real text**; it closes Owner gate 3, 4 and 5 |
| F6 identity and form of the rule | Gone: no rule |
| F7 probe output and controls | The PowerShell probe is gone. The new probe from inside has positive controls and fails on a missing reading: HL5-2. Completeness of the report: HL5-8 |
| F8 order and shared rule reader | The reader is gone. The order holds only with blocks built anew and a base with the merged predecessors: PLAN, Ordered lanes |
| F9 restore points | Not read in the trial. An input for the boundary for real text; the reading in the archive does not qualify it |
| F10 owner's instructions | Commands and password are gone. What the owner has to know stands in Q10, and the wording of every result in DESIGN, Report |
| F11 drive and target checks | Counting volumes is gone. Checks of the root and of what is deleted remain, as F2 |

Interruption concerns more than Replacement: also build, prepare, a live run, its report and discard. A path can leak through any output or error, not only through one: HL5-8.

## Scope fix round (2026-12-30)

Input: `review-scope/REVIEW.md` (68/100, nine findings), the lead's decisions D1 to D5, the plan files, the contract and reader on `dev`, Microsoft's pages on the Sandbox configuration file and command line, and facts read on this PC without administrator rights. Not scored yet.

### Decisions as built

- **D1, two kinds of run.** Offline tests in the normal account with stand-ins; Hermes and a model with the link only inside Windows Sandbox. The launcher's command needs three readings: its own process runs as `WDAGUtilityAccount` (switched off on this PC, so no host program has it), no address but loopback, one fixed drive. Else `OUTSIDE_SANDBOX`. The operator's word remains for two things: that he uses `live start` and not a Sandbox file of his own, and that nobody calls the Python functions directly with Hermes.
- **The whole link lives in the Sandbox**, with record, export, sessions and replacement on its own disk. Only programs go in and results come out. Reason: process IDs, marker, Jobs and purge then stay on one machine and unchanged, and one closing removes all of it.
- **D2, relay:** below. One change against the first candidate: two one-way folders in place of one, so that the Sandbox can place nothing where the host writes.
- **D3, invented text by construction.** The generator in `invented.py` takes only the name of a set. Every consumer compares all bytes with a fresh build. Install takes a name and no folder, questions come only from the set, and `synthetic: false` is refused by the parser on every path. Change against the example in D3: no free seed, because it would only be one more input. Change against the reviewer's manifest: comparing with the generator needs no list of digests that somebody has to keep.
- **Consequence: M3 is withdrawn.** The maintainer's exports cannot pass a check that admits only the generator. They are compared offline in the new lane HL6 and stay refused by the link. What is lost: a live run with the maintainer's files before the gate. Owner gate 3 now asks for it.
- **D4, one text of the requirements.** Clauses that differ have a trial and a real column. `P` marks what needs the owner's yes, asked with Q10. New clauses: R4f and R8g.
- **D5, questions:** below.

### Removed

- The sampling of connections and the comparison of two Hermes folders before and after (old HL4-6, HL4-8). A Sandbox without an adapter, probed from inside, and a disk that is thrown away say more with less.
- `--invented`, `--batch`, `--floor`, the fields `real` and `batch`, `BOUNDARY_MISSING`, questions over stdin, a free endpoint command, and `cases.py`.
- Admission of `synthetic: false` in HL2.
- The 10-second deadline, which had no source.

### Findings

| No. | Closed where |
|---|---|
| 1 boundary | DESIGN, two kinds of run, Boundary, Endpoint; R12a, R12b; HL3-10, HL3B-17, HL4-9, HL5-1, HL5-2; S0 before H0, M1 and M2. The separate question about a run in the normal account is not kept: no such run is planned |
| 2 real text | DESIGN, Invented text and the order of codes; R4f; HL0B-3, HL0B-4, HL2-5, HL2-6, HL3-18, HL3B-14, HL4-5, HL4-10, HL6-2. The manifest is refused in favour of the comparison with the generator, which has the effect asked for. The human reading is a duty of the review of HL0B. Program files are pinned by `package.json` (HL5-7) |
| 3 requirements | REQUIREMENTS, Clauses that differ; Owner gate 3; R7d and R8f are disclosed in Q10; R7b is `NOT_RUN` in the trial |
| 4 root and interruption | DESIGN, Roots and Replacement with commit points, marker deleted last; HL3B-3, HL3B-4, HL3B-7, HL3B-13, HL3B-16, HL4-4, HL5-7 |
| 5 wording | DESIGN, Report: three states and their whole text; `end.json`, `report.json`; audit digest explained; HL5-8, HL5-9 |
| 6 dispatch and contract | PLAN, Ordered lanes; HL0B with hand-written lists of fields and codes, the changed reply case and a neutral `asset.bin`; HL0B owns the check, HL2, HL3, HL3B and HL4 use it. Older blocks are void |
| 7 oracles | Sampling is gone, and with it its gaps. M1 has a completed part and a separate forced exit. HL4-7 names the one set of 14. 15 seconds replaces 10, with start and end named. `live` reads commit once a second (HL5-10). Index generated anew |
| 8 Sandbox experiment | DESIGN, Boundary, Folders, Relay, with what the relay exposes; S0 for start, stop, probe, maps and relay; one control case with the model before the other 13. Graphics memory beside a running Sandbox is seen in that case |
| 9 record | The table under Kit scope decision above; the first line of this file |

### Section 1 of the review, point by point

| Point | Now |
|---|---|
| 1 operator starts any model command | The endpoint is one of two programs of the link. The host's model command is written once by `build` and used only by `live` |
| 2, 3 command of Hermes, two tools | Unchanged, with both programs in the read-only package |
| 4 settings are no boundary; instruction only advises | Said so by the split: the Sandbox shuts in, the settings do not count as proof. Injection cases are a claim about these cases only |
| 5 checks control no rights | R8b and R12a are separate; no check of the guard is used as proof of isolation |
| 6 linked programs reach the owner's files | Not in the Sandbox: four mapped folders of invented content. Relay and model on the host do; they are named as trusted |
| 7 Jobs and samples | Jobs only for lifetime. No samples |
| 8 Sandbox first, relay qualified, offline work goes on | Taken over as D1 and D2 |

### Relay in short

`relay.py` in the Sandbox stands in the place of the model server and writes each request as the next numbered file into `request/`. `relay.py` on the host opens only that number, checks a closed list of fields (text only, the two tools), builds a new request for its own loopback model and writes the answer into `reply/`, which the Sandbox can only read. Limits: 1 MiB, 256 KiB, 256 requests, 300 MiB in all. **It exposes** the parser and template of the model server to strings from the Sandbox, computing time and memory, up to 300 MiB of disk, and request texts as files until `discard`. It opens no path, address or command. Other ways and why not: DESIGN, Relay.

### Lanes

| When | Lane | Ready line after the score |
|---|---|---|
| Now | HL0B | `Ready HL0B: score SCORE, base 2e14ca6 or later, carried hermes-contract` |
| After HL0B | HL2, HL3, HL3B side by side | base with HL0B merged, carried its suffix |
| After these three | HL4 | base with all three merged, carried their suffixes |
| After the yes to Q10 and HL3B | HL5, then S0; H0, M1 and M2 after HL4 | base with HL3B merged |
| After the answer to Q9 | HL1, then HL6 (also after HL2) | HL6: base with HL2 merged |

HL5 could be built without the yes. It waits because only a live run uses it. HL0, HL0B, HL2, HL3, HL3B and HL4 wait for no answer.

### Questions for the owner

This list replaces all earlier ones; the full text is in PLAN.

- **Q9.** Does the knowledge-base side take on the exporter? Recommended: yes. A no: no HL1, no HL6, no real export; the trial goes on.
- **Q10.** May agents start Windows Sandbox on this PC for live runs with invented text, and are the clauses marked `P` agreed? Recommended: yes. A no: only the offline lanes are built, no live run. It includes the former Q11.
- **Q1, Q2, Q4** at the gate for real text, unchanged. **Q3, Q5, Q6, Q7** stay withdrawn.

### For the lead

- `_pkg/briefs/w9-hermes-exporter.request.md` asks for `synthetic: false` in the delivered files. HL1 now asks for `true`. Change that paragraph, or send the correction if the request is out.
- The host root `_pkg/hermes-link` may need an exception in the size and age checks before S0.
- The copy of this plan under `cognia/ops/lead/` and the tracker are older.

### Note for the reviewer of the delta look

The delta is everything but HL0, HL1's faults, Two tools and most rows of HL2 and HL3. Most worth a look: whether any way leads other text past `is_invented`; whether the three readings are enough for the launcher's claim; whether HL5-3 and HL5-4 cover the host side of the relay; whether a sentence of the report says more than its checks; and whether withdrawing M3 is acceptable. The Sandbox is the shell of the trial and not offered as boundary for real text.

### Checks

- Coverage index generated from the tables: 48 clauses, 80 tests in eight lanes (HL0 included), 10 seeded faults, 4 live runs; no clause without proof, question or gate, no test without a clause. One test name stands twice on purpose, HL0-1 as merged and as changed by HL0B-2.
- `Owned` rows: 51 entries; only the two contract files are named twice, by HL0 (merged) and HL0B.
- Searched REQUIREMENTS, DESIGN and PLAN for the withdrawn words (account, rule, kit, password, M0, M3, `--invented`, `real`, `BOUNDARY_MISSING`, sampling, Q11). What is left says that something is not used, describes the merged HL0, or names what HL0B removes.
- Links and headings between the plan files resolve. No drive root or host path stands in them.
- Read on this PC: the feature Windows Sandbox is on, Hyper-V is off; `WindowsSandbox.exe` and `wsb` are present and `wsb` offers start, list, exec, share, stop, connect and ip; `WDAGUtilityAccount` exists and is switched off; about 20 GiB of free commit.

### Not checked

- No Sandbox, Hermes, model, test, lane tool or block builder was run. Everything DESIGN lists as open until S0 is open.
- Whether Hermes with a real model works with `streaming: false` for up to 420 seconds and which fields it sends; H0 and M2 show it. The Hermes trial used streaming with the model.
- That building and comparing `A-full` at each server start stays within 15 seconds; M1 measures it. If not, the cap or the size of `A-full` goes down.
- The time limits, 8 and 28 GiB and the relay limits are estimates from the trial's figures.
- Whether the lane tools read the new blocks as before; the form of the headings and `Owned` rows is kept.

## Offline split (2026-12-30)

Input: `review-scope2/REVIEW.md` (75/100, F1 to F9), the lead's decision to split instead of a fourth full round, the plan files, and read-only looks at `dev` (`2e14ca6`): contract and tests of HL0, `canon_snapshot.py`, `_windows_job.py`, `test_g1.py`, the lane tools, and the stand-in server of the Hermes trial. Not scored yet. This section replaces the lane table, the notes and the open points of the scope fix round.

### The line

**Offline** is what runs under pytest in the normal account and starts neither Hermes nor a model: HL0B, HL2, HL3, HL3B, HL4, and HL6 after Q9. It is complete in REQUIREMENTS, DESIGN and PLAN. **Live** is all that only a live run needs: Sandbox, relay, model server, package and runtime copy, host folder with its deletion, start and stop of the Sandbox, report, S0 to M2. It is an open design with 17 conditions (DESIGN, Open part); the text the reviewer saw is moved to the [draft](archive/LIVE-DRAFT-2026-12-30.md).

Seams that were cut:

- Contract of HL0B: no relay, Sandbox, report, host folder, live codes or model variant.
- HL3B: the runtime copy (HL3B-12) and the deletion of a root (HL3B-16) went to the open part, because only a live run uses them; no offline command deletes a root. `root.py` knows only the link root.
- The endpoint is only the stand-in. `--variant`, `--only`, `model_command` in `launch.json` and the reasoning effort went with the real model.
- Files, names, parameters and results that side-by-side lanes share are fixed in DESIGN, Call seams, together with the form of a tool result, which HL2 writes and the stand-in of HL3B reads.
- HL5 starts after HL4, so it uses the merged Job functions and commands.

### Findings

| No. | Closed offline | Carried |
|---|---|---|
| F1 | The launcher takes no command, question or file, and builds both command lines itself; a changed `launch.json` refuses before any start (DESIGN, Call seams; HL3-20, HL3-10, HL4-5, HL4-9) | 1, 2, 6 |
| F2 | Only the stand-in endpoint has an own small request check (HL3B-18). No other part touches offline work | 4, 5, 6, 7 |
| F3 | Questions and served entries come from the checked bytes, all four files are compared again before each question and result, the generator is pinned by an independent copy and by fixed digests, every entry has a refusal with a sign-of-start check and a good control (HL0B-3, HL2-5, HL2-6, HL3-18, HL3-19, HL3B-14, HL4-10) | 3: identity of the package. It has no offline user, and its layout depends on S0 |
| F4 | `root.json` is written last, a half-made root is never adopted; one commit point per step, Close before its commit has not happened; a lost record is not repaired; coherent rollback named as not noticed (R4e, R6c; HL3B-1, HL3B-7, HL3B-8, HL3B-19) | 8, 9, 10 |
| F5 | One line per case, a missing or double one is no success, no reply text in any output (HL4-7) | 10, 11, 12 |
| F6 | PLAN, gate per lane; DESIGN, Call seams; wording of R4e, R6, R7a, R8d, R12a | 16 |
| F7 | HL6-1 to HL6-3 with a verifier and a valid tampered file, HL6 named as offline comparison only, Owner gate 3 asks for the independent run end to end, coverage index separates product, fixture and open evidence | none |
| F8 | None: no offline lane measures | 13, 14, 15 |
| F9 | Request file corrected, below | none |

The reviewer's notes on weak oracles are worked into HL0B-1 and HL0B-6 (now counted as fixture checks), HL0B-3, HL2-5 with the new HL2-18, HL4-5 and HL6-2.

### Conditions carried

In DESIGN, Open part, each with its finding: 1 who starts what (F1), 2 refusal before the start (F1), 3 identity of the package (F3), 4 form of the relay (F2), 5 transport of the relay (F2), 6 model server (F1, F2), 7 mapped folders (F2), 8 host folder (F4), 9 life of the Sandbox (F4), 10 leftovers on the host (F4, F5), 11 when a run is complete (F5), 12 what a report says (F5), 13 S0 can stop everything (F8), 14 what S0 and H0 measure (F8), 15 M1 and M2 (F8), 16 files and seams (F6), 17 what the owner is told (section on Q10).

### Corrections to the request file

`_pkg/briefs/w9-hermes-exporter.request.md`, for the receiver:

1. Section 2, `synthetic`: now `true` in both deliveries, not `false`. The files are compared offline and never installed, published or served.
2. Section 3, item 1: sources from an invented repository of their own, in a folder with neutral names.
3. Section 3, item 3: the audit report is exactly the bytes behind `audit_receipt_sha256`; no real path, repository or machine detail in any file.
4. Section 3, new item 4: `inventory.json` with the readable IDs and the cited line ranges, not made by the exporter. The seeded faults are now item 5.
5. New sentence on what a delivery is used for.

### Lanes, each checked against the plan

| Order | Lane | Files | Tests | Block can be written |
|---|---|---|---|---|
| 1 | HL0B | 5, two of them from the merged HL0 | 7, one control | Yes. Ready line stands in PLAN with `score OPEN` |
| 2, side by side | HL2 | 8 | 18, two controls | Yes, after HL0B has merged |
| 2 | HL3 | 8 | 18, one control | Yes, after HL0B |
| 2 | HL3B | 10 | 15 | Yes, after HL0B |
| 3 | HL4 | 7 | 8 | Yes, after these three |
| after Q9 | HL1, HL6 | HL6: 2 | 10 faults, 3 | HL6 needs the delivery |
| later | HL5 | none fixed | none counted | No, open design |

No file belongs to two of these lanes or to the open part. Only HL0B has its predecessor merged, so it has the only new Ready line. Each red cause is a missing module, function or helper, a stub, or the old contract; controls are named as such.

### For the lead

- **Order of S0 and the open design.** The open design is settled after S0, but S0 needs some code of HL5. Recommended: after the yes to Q10 settle and check the small part for S0 first (conditions 1 to 3, 7 to 9, 13, and 4 to 6 as far as S0 sends files), run S0, then settle the rest.
- **Q10.** One new `P` clause: rollback in R4e. The wording says now that a yes starts nothing by itself and that traces can stay. If Q10 is already with the owner, send these two points after it.
- R6c, R7a and R8d are worded more exactly; their aim is the same.
- Tell the receiver of the request file the five corrections.
- The copy of this plan under `cognia/ops/lead/` is older.

### Note for the reviewer

Please look only at two things: whether HL0B, HL2, HL3, HL3B and HL4 can be built from the plan as it stands, and whether the seam holds, so that none of them needs anything from the open part. The open part is not offered for a score. Most worth a look: DESIGN, Call seams and Replacement; `build_runtime` in HL0B; HL3-18 to HL3-20; HL3B-7 and HL3B-19; HL2-18; HL4-5 and HL4-10.

### Checks

- Coverage index generated from the tables: 48 clauses, 84 tests in eight lanes (HL0 and the 10 faults of HL1 included). 30 clauses covered offline, 1 on the side of the link only, 7 wait for Q9, 5 for the open part and not covered (R7c, R8a, R8g, R12a, R12c), 5 are disclosure, gate or `NOT_RUN`. Many of the 30 have a further part in the open part; the index names it.
- `Owned` rows: 45 entries, only the two contract files twice, by HL0 (merged) and HL0B.
- Links and headings between the plan files resolve; no drive root in the plan files. The form of the Ready line was read in `lane_ready.py`, which refuses it until `OPEN` is a number.

### Not checked

- No test, lane tool, block builder, Sandbox, Hermes or model was run.
- That a copied Python program with a `._pth` file starts the way `build_runtime` needs; HL0B-7 shows it, and the fallback is in the lane.
- That building the sets, `A-full` included, at every check is fast enough; the time is measured in the open part.
- That real Hermes accepts the replies of the stand-in and the changed server entry: open until H0.

## Offline fix (2026-12-30)

Input: `review-split/REVIEW.md` (75/100; `READY HL0B: 90`, `HL2: 89`, `HL3: 84`, `HL3B: 83`, `HL4: 81`; findings S1 to S9), `REQUIREMENTS.md`, `DESIGN.md`, `PLAN.md`, `STEP9-PREP.md`, and read-only checks of `dev` (`2e14ca6`: `contract.py`, `test_hermes_link_contract.py`, `canon_snapshot.py`) and `_pkg/briefs/w9-hermes-exporter.request.md`. All nine findings are addressed: S1–S8 closed at the cause in the plan files, and S9's request-file corrections listed below for the lead (request file untouched) with HL6 updated in `PLAN.md`.

### Findings S1 to S9

| No. | Status | Closed where (file and lines) |
|---|---|---|
| S1 | Closed | `DESIGN.md:79, 121-158, 174, 184, 198-200`; `PLAN.md:74-96, 152, 173, 182, 193, 219` (`verify_runtime` and `read_verified_profile` owned by HL0B in `schema.py`, `RUNTIME_INVALID`, base-interpreter `build_runtime` with explicit `._pth` roots and no `import site`, no fallback on copy failure, HL0B-7 origin witnesses, HL0B-8, HL3-20, HL3B-9, HL4-10) |
| S2 | Closed | `DESIGN.md:91-98, 102-135, 141-156, 191, 200`; `PLAN.md:80-96, 122-144, 195, 208-219` (parent/root pre-creation check, checked handles rejecting reparse points/non-regular files at managed children -> `ROOT_UNSAFE`, unlink-only in Purge, `read_bounded_file` with `MAX_META_BYTES`/`MAX_AUX_BYTES`, direct MCP `SESSION_INVALID` check before any `server.json`/`evidence.jsonl` write, genuine stand-in session in HL4-10) |
| S3 | Closed | `DESIGN.md:93, 166-178, 188, 191`; `PLAN.md:163, 185-192, 199` (Publish requires completed Purge with empty `work/` and exact 4-file `export/`, all commit/restart predicates for initial and repeated `prepare`/Close/Purge/Install/Publish, OS file lock release-on-death semantics, quiescence verified before marker removal, HL3B-2, HL3B-3, HL3B-7, HL3B-19) |
| S4 | Closed | `DESIGN.md:33-34, 53-68, 100-156, 200`; `PLAN.md:74-96, 122-144, 182-196, 208-219` (one shared offline schema and binding helper in HL0B `schema.py`, canonical initial disabled record and invariants, duplicate/unknown/strict-type checks, field-to-field handoff/record binding, unified refusal precedence table, frozen admitted state and guard inputs, named direct internal entry `parse_link_export` in HL2-18, code-only MCP stderr/evidence) |
| S5 | Closed | `DESIGN.md:26, 186, 204`; `PLAN.md:92, 142, 198, 213, 217` (two frozen typed request/tool-history shapes in `stand_in.py`, admitted-set bound questions and tool results with novel opaque string only in typed `target` slot, HTTP 400 fixed code with no reflected text in replies or logs, lexical miss guarantee, `kb_read` control stripping in HL2-16/HL4-7, HL3B-18) |
| S6 | Closed | `DESIGN.md:62-66, 121, 124, 151, 191-203`; `PLAN.md:152, 160-163, 208-217` (`LaunchSession` returning immutable `expected_case_ids` before first case under exclusive `work/session.json` reservation, exclusive `work/results.jsonl` ownership, explicit outcome precedence and `SERVER_EXIT_GRACE_SECONDS`/`SERVER_ENDED_EARLY`, HL3-6, HL3-7, HL3-9, HL4-7) |
| S7 | Closed | `REQUIREMENTS.md:32, 41`; `PLAN.md:33, 86-96, 126-144, 156-173, 185-199, 211-219, 255-308` (offline test hygiene `python -I -B -m pytest` and disposable cleanup, R4a/R4f/R8e/R12c scoping, separate control/fixture/product columns marked planned until run, tightened oracles across HL0B/HL2/HL3/HL3B/HL4, hand-updated Coverage index) |
| S8 | Closed | `DESIGN.md:254-255, 260-261, 264`; `PLAN.md:17-18` (added F3 spool-origin qualification to condition 7, start/discard quiescence serialization to condition 8, explicit deterministic S0 latency bound to condition 14, Protected Client default to condition 13 and Q10, and recorded ~8 GiB free-commit headroom shortfall to condition 17 and Q10) |
| S9 | Closed in HL6; request corrections listed for lead | `PLAN.md:223-235` (HL6-1 independently supplied neutral repo/report identity + wrong-origin negative; HL6-3 explicit `al-1` version check); `_pkg/briefs/w9-hermes-exporter.request.md` untouched per brief, exact corrections listed below |

### Unified rules and design choices

1. **One shared offline schema and verifier module (`system/hermes_link/schema.py`, owned by HL0B).** Instead of duplicating record parsing, size caps, reparse-point checks, profile verification, and runtime validation across HL2, HL3, HL3B, and HL4, HL0B owns `schema.py` (standard library only, legally imported by `system` and `application`). This adds two non-overlapping files to HL0B (`schema.py` and `test_hermes_link_schema.py`) and one product test row (`HL0B-8`).
2. **One offline runtime and verified-profile-bytes rule.** `verify_runtime` checks approved base interpreter binary identity, explicit `._pth` roots (no `import site`), `runtime.json`, and fixture script hashes (`RUNTIME_INVALID`). `read_verified_profile` reads the three profile files once via `read_bounded_file`, verifies `profile_sha256`, and returns immutable bytes passed directly into command construction and `home/config.yaml` without reopening files.
3. **One checked-handle bounded-read and containment rule.** `read_bounded_file` enforces file type (no reparse points -> `ROOT_UNSAFE`) and caps (`MAX_SNAPSHOT_BYTES`, `MAX_META_BYTES`, `MAX_AUX_BYTES`) on the open handle before allocation. Direct MCP entry validates `session.json` and active launcher/endpoint identity (`SESSION_INVALID`) before any `server.json` or `evidence.jsonl` write.
4. **One refusal precedence and outcome precedence table.** All three new codes (`RUNTIME_INVALID`, `SESSION_INVALID`, `SERVER_ENDED_EARLY`) and three new limits (`MAX_META_BYTES`, `MAX_AUX_BYTES`, `SERVER_EXIT_GRACE_SECONDS`) are defined once in `DESIGN.md` and mirrored in `contract.py`.
5. **HL4-2 subprocess guard testing without a production override.** To satisfy S7 without adding a test-only CLI backdoor, HL4-2 combines (a) in-process wiring tests with injected readers for deterministic fault coverage and (b) real `hermes_link_main` subprocesses with real triggerable faults (edited profile, tampered runtime, stopped/wrong-PID listener, corrupt/unreadable profile file).

### Per-lane changes and ownership check

- **HL0B** (predecessor: merged HL0 `2e14ca6`): +2 owned files (`src/cognia/system/hermes_link/schema.py`, `tests/system/test_hermes_link_schema.py`, now 7 files); +1 test (`HL0B-8`, now 8 tests); `build_runtime` pinned to base interpreter + explicit `._pth` + `runtime.json` with no fallback; HL0B-1/2/3/6/7 tightened.
- **HL2** (predecessor: HL0B): owned files unchanged (8); tests unchanged in count (18); adds named direct internal entry `parse_link_export`; HL2-1/2/5/6/7/8/11/16/18 tightened; R4a removed from HL2-5.
- **HL3** (predecessor: HL0B): owned files unchanged (8); tests unchanged in count (18); `run_cases` returns `LaunchSession` before first case; consumes `schema.py` verified profile bytes and `verify_runtime`; HL3-1/2/3/4/5/6/7/8/9/10/11/13/14/15/20 tightened.
- **HL3B** (predecessor: HL0B): owned files unchanged (10); tests unchanged in count (15); consumes `schema.py`; adds OS lock release-on-death, Publish Purge-proof precondition, exact commit/restart predicates, and constrained stand-in protocol; HL3B-2/3/4/7/8/9/10/13/14/18/19 tightened.
- **HL4** (predecessors: HL2, HL3, HL3B): owned files unchanged (7); tests unchanged in count (8); adds direct MCP `SESSION_INVALID` validation, exclusive `results.jsonl` ownership, and `LaunchSession` manifest checks; HL4-1/2/3/4/5/7/10 tightened.
- **HL6** (predecessors: HL1, HL2; Q9-gated): owned files unchanged (2); tests unchanged in count (3); HL6-1 and HL6-3 tightened for S9.

**Ownership non-overlap check:** 40 distinct owned files across HL0B–HL4 (7/8/8/10/7), zero overlaps. Across all lanes including merged HL0 (5) and HL6 (2): 47 ownership entries, 45 unique paths (only `tests/fixtures/hermes_link/contract.py` and `tests/integration/test_hermes_link_contract.py` appear twice, intentionally updated sequentially from merged HL0 to HL0B).

**Coverage index:** Updated by hand in `PLAN.md` (marked as updated by hand; coverage generator script could not be run under the granted shell commands). All 48 clauses and all 85 test IDs (HL0: 5, HL0B: 8, HL1: 10, HL2: 18, HL3: 18, HL3B: 15, HL4: 8, HL6: 3) were cross-checked by hand; five wholly deferred clauses (`R7c`, `R8a`, `R8g`, `R12a`, `R12c`) remain uncredited.

### Corrections for `_pkg/briefs/w9-hermes-exporter.request.md` (for the lead, S9)

File not edited (outside output folder). Apply these three corrections before sending or as an addendum:

1. **Section 3, items 1 and 3 (neutral absolute paths, no machine/account detail):** State that the exporter runs the actual audit against the two explicit absolute paths in a wholly invented workspace under neutral names, shares the exact digest-bound report with only approved neutral absolute paths, and rejects any machine or account detail before sending. If actual parent paths cannot be shared safely, agree an invented logical path mapping first while retaining the separately verified local same-repository check. Do not send any actual host path containing a machine or account detail.
2. **Section 3, item 3 / cover note (independent expected origin identity):** Ask the delivery cover or an out-of-band note (independent of the exporter's own audit output) to state the expected neutral repository and report path identity so HL6-1 can verify origin without self-reference.
3. **Section 2 (`al-1`):** Confirm `allowlist_version` is `"al-1"` and note that HL6-3 checks that exact version string expressly.

### Note for the reviewer of the next look

Review **HL0B's readiness first** (it is dispatched first and every parallel lane builds on it): `PLAN.md:74-96`, `DESIGN.md:79, 100-158` (`schema.py` record/handoff schema, `read_bounded_file`, `read_verified_profile`, `verify_runtime`, `build_runtime`, and HL0B-1 to HL0B-8). Then check HL2, HL3, HL3B, HL4, and HL6 against S1–S9 and the Coverage table. The Open part (`DESIGN.md:236-264`) was touched only for S8's five carry omissions and is not offered for a score.

### Not checked

- No product tests, `pyright`, lane tools, block generator (`lane_block.py`), `lane_ready.py`, or coverage generator script were run (outside granted tools/scope).
- `rg` verified zero drive-root or host paths in `REQUIREMENTS.md`, `DESIGN.md`, `PLAN.md` and `STEP9-PREP.md` (only `http://127.0.0.1:<PORT>/v1` matched the URL colon pattern).
- Runtime behavior of `FILE_FLAG_OPEN_REPARSE_POINT`, `LockFileEx`/`msvcrt.locking`, `sys._base_executable` copying, and `._pth` isolation remain to be verified when HL0B, HL3, HL3B and HL4 run their tests.

## Cut to slice A (2026-12-30)

The plan of this folder failed five checks in a row, because each fix added surface that brought new findings. The lead's decision was to cut instead of fixing the five lists. [Slice A](../hermes-reader/PLAN.md) is now the only part being built: one lane (HR1), 13 clauses, 5 owned files, score OPEN.

**What was cut, and why reading does not need it**

- The product's own generator and the sets `A-full` and `cases`: the merged contract already builds A and B. The product holds only the digests of these two and admits nothing else.
- Control record, handoff check, root, installation, publication and replacement: the reader takes a folder, reads it once and writes nothing.
- Runtime copy and manifest, interpreter pinning, profile, launcher, Jobs, stand-ins, evidence file, trial report and measurements: they exist for running other programs, and the slice runs none.
- The start as a program: the server runs in the test process over memory streams, as the present MCP tests do.

**Later slices, in this order.** Each gets its own small plan and score, and takes from this folder only what it needs.

1. **Record and withdrawal:** the control record, the check before each result, and closing. Offline.
2. **Root and replacement:** the disposable root, purge, install and publish. Offline.
3. **Start as a program:** entry point, one server per question, evidence file. Offline.
4. **Launcher and runtime:** launcher, Jobs, profile, stand-ins and the trial with its cases. Offline, and the slice where most open findings lie. Worth starting only if live runs are allowed.
5. **Live runs** with invented text in Windows Sandbox: open design.
6. **The maintainer's exports** (HL1, HL6): needs slice A only and can come at any time after it. The digests in the reader do not admit these files; HL6 reads them with the ordinary reader.

**What the owner's questions still gate**

- **Q9:** only slice 6. A no leaves the other slices as they are.
- **Q10:** slice 5 and the clauses marked `P`. A no also removes the reason for most of slice 4.
- Slice A waits for neither. Real text stays behind the owner gate.

**Checked for the cut:** a probe in memory gave the digests of A and B. A second one built the index of A with the merged code; all seven queries of the contract found exactly their line, and "winter sail cover" its own. The parsing part of `lane_block.py`, run without writing, gives the five owned files, and the pattern of `lane_ready.py` matches the Ready line once a number replaces `OPEN`. No product test was run.

**Not checked:** the slice has had no independent review. Test time, the full suite with the parser split, `pyright` and the lane tools as a whole are `NOT_RUN`. `lane_block.py` needs `REQUIREMENTS.md` and `DESIGN.md` beside the new plan (one line each); they are not written. The findings of the five reviews on the other lanes stay open.

### After the look

The strict reviewer gave slice A 76/100 with eight findings ([review](../hermes-reader/review/REVIEW.md)). All are worked into the plan in one pass; it is 1 lane, 14 clauses and 5 owned files, and its score stays OPEN until the next look.

- **1, parser split:** recipient check before the file is opened, pinned by the new test in HR1-1.
- **2, wheel:** HR1-14 builds the real wheel in the test instead of a manual check by the lead. The parsers are marked internal.
- **3, admission:** `EXPORTS` is a frozenset of digest pairs (HR1-2); bounded single reads and no stream access on refusal (HR1-4, HR1-7, HR1-13). Redirected folders are not refused: digests decide what is served, not what is opened.
- **4 and 5, tests and results:** a fresh session per query, literal messages, token form, sizes and exact protocol codes (HR1-5 to HR1-12).
- **6, clean-up:** own `--basetemp`, removed by whoever runs the tests. Lane tools set none, so pytest keeps its last three runs there.
- **7, note:** the session lifetime stands in both tool descriptions, in the lane's result and in Purpose.
- **8:** the two one-line files exist; this replaces the note above that they are missing.
- **Removed:** the names in `EXPORTS`, the column "Would catch" and the attack table. **Not checked:** product tests, a wheel build (only its file list was read), test time, `pyright`, the lane tools as a whole.

### After the second look

90/100 ([review](../hermes-reader/review2/REVIEW.md)); all six findings are in the [plan](../hermes-reader/PLAN.md), score OPEN.

- **1:** Admission design (one `read(cap + 1)`) and HR1-7. **2:** "Test run and clean-up". **3:** HR1-10, requirement row R5e; R5f.
- **4:** HR1-4. **5:** HR1-9. **6:** HR1-11 and error table row `INVALID_PARAMS`.
- All placed; the plan text is condensed, and R5f is marked "exercised reader paths".

## Exporter request after slice A (2026-12-30)

`_pkg/briefs/w9-hermes-exporter.request.md` rewritten against `dev` `d234b61` (7,440 -> 7,356 bytes); not sent. Code: `app` = `application/hermes_link.py`, `snap` = `retrieval/canon_snapshot.py` (both under `src/cognia/`), `contract` = `tests/fixtures/hermes_link/contract.py`, `T` = `tests/application/test_hermes_link.py`, `TI` = `tests/integration/test_hermes_link_contract.py`.

### Changes

1. S9-1: report paths only under neutral invented names; check for machine or account detail before sending; else agree a logical path first. Source: `review-split/REVIEW.md` S9.
2. S9-2: the cover note states the expected repository and report paths, apart from exporter output. Source: S9; `contract` `_HANDOFF_FIELDS` has no such field.
3. S9-3: `allowlist_version` is exactly `al-1`, compared by us. Source: S9; `snap:198` accepts any 1 to 64 characters; `tests/retrieval/canon_fixtures.py` writes `al-1`.
4. The 16,777,216-byte cap covers the allowlist too and is no longer called an estimate. Source: `app:19,66`; `T::test_limits`.
5. A line over 4,096 bytes can be found, not read. Source: `app:134-137`; `T::test_limits`.
6. "Never strips" was wrong: control characters other than tab are removed from shown text; a lone CR is no break. Source: `app:74-76`, `snap:276-289`; `T::test_controls_are_stripped`.
7. Only `id` is shown to the reader, not `path`. Source: `app:90-91,120-125,150`.
8. `id` and `path` also allow no empty segment and have at least 1 character; hashes are lowercase hex. Source: `snap:134-142,336-347`.
9. The reader admits only the two pinned invented pairs, so it will not serve the delivery. Source: `app:29-39,66`; `T::test_only_a_pinned_export_is_admitted`.
10. Removed: local model, lead PC, installed or published, real connection, replacement of the earlier export, host path of the delivery folder, "Hermes" in the title. One line names what is left open. Source: slice A has no start, publication or replacement (`mcp/hermes_link.py:1`; "Cut to slice A" above).

### Checked without change

- UTF-8 without BOM, LF after every line, no duplicate key or extra field at 1.0: `snap:361-385,302-309,325`.
- Header fields, commit form, `record_count`, `body_sha256`: `snap:310-321,380-387`.
- Roles, entry hash, withheld ID form and fields, IDs unique over both kinds: `snap:107,334-347,401-417`.
- Four allowlist fields, `commit` equal to `snapshot`, `recipient` `local`: `snap:195-207,375-376`; `TI::test_exports_fit_the_current_reader`.
- `synthetic: false` refused: `snap:372-373`; `T::test_only_a_pinned_export_is_admitted`.
- Six `handoff.json` fields and three digests: `contract` `_HANDOFF_FIELDS`, `build_export`; `TI::test_exports_fit_the_current_reader`.

### Limits of this check

- Grade rules, the four open points, the audit and its faults, `inventory.json` and the file name `audit-report` are exporter duties that the merged contract does not define (it has only `audit_receipt_sha256` and `policy_revision`). Kept: without them there is no exporter to ask for.
- The export folder is not written in the request; the lead names it when sending.
- Code and tests were read; no test was run (`NOT_RUN`). No independent review.

## Slice B (2026-12-30)

[Slice B](../hermes-serve/PLAN.md), the reader as a process: one lane (HR2), 9 clauses, 2 owned files. The start comes before record and withdrawal (lead's answer Q-B2), so the order under "Cut to slice A" changes there.

### After the look

68/100 with nine findings ([review](../hermes-serve/review/REVIEW.md)). All are in the plan, whose score stays OPEN until the next look. Lines are those of `hermes-serve/PLAN.md`.

- **1, process cleanup:** a synchronous helper owns the tree with a kill-on-close job, started suspended; the SDK client runs inside that job; clean-up has limits of its own; stuck-tree plant with a handshake. Lines 82-88, 92, 98. Narrowed: process tests run on Windows only (no POSIX process group; the repository has no CI folder), line 15.
- **2, order of admission:** arguments, one admission, then streams on the identical snapshot; silent open input; a changed byte in each file; `--help`; recorder test. Lines 54, 60, 93, 94.
- **3, internal failure:** the table is limited to `main` and the named exchanges, with the wait for end of input beside it; second plant in the running session. Lines 56-65, 99.
- **4, wire and red causes:** bytes, both outputs drained with a cap, framing, metadata, LF without CR, exact Korean bytes. Lines 71-78, 86, 92, 95.
- **5, exact oracles:** full hit lists, capabilities, schemas, refusal objects, read after the cap and in the second start. Lines 92, 96.
- **6, observer:** flags, record in `finally`, allowed descriptor wrap, observed SQLite, transient loopback listener, own plant. Lines 98, 102-111, 121.
- **7, scope:** command from the checkout, `-P` and `-B` stated narrowly, digest gate, draft link and blanket sentence removed. Lines 13, 15, 21-31, 48, 52, 133.
- **8, guards:** the complete `[project.scripts]` mapping in a new control; tool count on the wire; release checks. Lines 92, 100, 113, 123.
- **9, dispatch:** scope and the wait for end of input stand inside the lane block; one argument with the seven paths of the test command. Lines 37-39, 48, 65, 119.

**Checked:** probes in memory, without files: a suspended start in a job holds redirector, interpreter and nested child, and ending the job ends all; the SDK client works inside such a job and leaves it empty; the three queries give exactly the hits written in HR2-1. The parsing part of `lane_block.py` gives the two owned files. **Not checked:** product tests, a start on a real export folder, test time, `pyright`, the lane tools as a whole.

### After the second look

89/100 with seven remaining items ([review](../hermes-serve/review2/REVIEW.md)). The plan's score stays OPEN. Lines are those of `hermes-serve/PLAN.md`.

- **1, process cleanup:** lines 84, 87, 98: owned job, guaranteed closure.
- **2, factory call:** line 93: factory and entry separate.
- **3, end-of-input wait:** lines 65, 127: possible wait only.
- **4, envelope and diagnostics:** lines 86, 93, 94: envelope and exact stderr.
- **5, exact payloads:** lines 80, 92, 96: ordered, full objects.
- **6, sockets:** line 98: pair limit restored.
- **7, proof statement:** line 13: EOF proof on A.

## Slice C (2026-12-30)

[Slice C](../hermes-withdraw/PLAN.md), withdrawal for a running session: one lane (HR3), 11 clauses, 4 owned files. Changed or missing export files withdraw; no control record (lead's answers Q-C1 to Q-C4). It carries the four helper follow-ups of slice B (backlog 105).

### After the look

79/100 with eight findings ([review](../hermes-withdraw/review/REVIEW.md)). All are in the plan, whose score stays OPEN until the next look. Lines are those of `hermes-withdraw/PLAN.md`.

- **1, reach of the claim:** a change that is still in place at the next valid check; final after detection; separate reads, reversed changes, prepared results and unexpected errors named as limits. Lines 11, 13, 15, 30, 53, 64, 148.
- **2, finality and hidden calls:** one `PermissionError` with the files present; no `Session` call and no file read after detection; invalid calls note nothing; red cause of the check error. Lines 100, 101, 103, 119-122.
- **3, process clean-up:** guard from job creation, order of the fallback, first-error rule, stuck tree for the plants, test recovery apart from the oracle; the query case is now red for its order, not a control. Lines 89, 105, 108, 110, 125, 130.
- **4, Windows and fixtures:** separate working folder, unused sibling, verified changes, staged B, two files only, natural end of all three children, exact seeds and queries, product opens only, cost. Lines 70, 112, 118-120, 122, 123.
- **5, helper oracles:** both methods with malformed results, envelope and ID cases, six ordered reports with duplicates seen before the dict, live descriptor copies. Lines 90-92, 106-108, 126-128.
- **6, merged text:** complete table of old and new; the two docstrings; R5a and R11a separated. Lines 27, 32, 74-85, 124.
- **7, test run:** two more named guards, quoted paths, absence check, 23 outer starts, wall time apart from limits. Lines 124, 132, 136-142.
- **8, dispatch:** what the lead does with the Ready line, the four owned paths and the seven test paths. Lines 36-40.

**Added by the writer:** in the join case of HR3-8 the exercise raises an error of its own, so that the rule for a primary exercise error has a test (line 125). **Checked:** the plan read once as a whole; the parsing part of `lane_block.py`, run in memory, gives the four owned files; the lane line and the test command hold the same seven paths. **Not checked:** product tests, red and green runs, renames and job plants on Windows, test time, the lane tools as a whole.

### After the second look

Approve, 95/100 ([review](../hermes-withdraw/review2/REVIEW.md)). Its three remaining edits are in the plan; lines are those of `hermes-withdraw/PLAN.md`. Product tests stay `NOT_RUN`.

- **1, lines 53 and 68:** detection needs a change still observable when its file is checked and no unexpected exception; a temporary open failure makes the connection refuse later valid export calls, a fresh connection reads again.
- **2, line 125:** join arm: first reader join fails before the stdin-close plant; both joins attempted; the exercise error is primary, with the join failure as its first cleanup note.
- **3, line 114:** HR3-1 to HR3-5 and the HR3-7 suffix oracle in the MCP test file, HR3-6 and HR3-8 to HR3-11 in the process file; line 124 (the guards HR3-7 selects) is unchanged.

### After the merge

Merged and pushed: `dev` `4f10776` (lane commits `1c66d94` and fix `a84c5b0`). A running session now refuses with `EXPORT_MISMATCH`, final for the session, once a valid tool call finds the export folder or one of its two files gone or no longer the admitted bytes; the process runs until its input closes. The limits of that claim are in the [plan](../hermes-withdraw/PLAN.md). Nothing live has run.

- **Writer:** red 19 failed, 133 passed; green 152 passed; 36 of 36 wrong variants caught; process file 39.4 s wall in the fix round (`_pkg/briefs/w8-hermes-withdraw.writer.md`).
- **First run:** full suite 4,418 passed, 5 skipped, 28 deselected; reviews 89 (changes) and 99 (approve); stopped. The blocking finding was in the wire test helper (decoder errors, repeated members), not in product code.
- **Fix round 1:** focused 65 passed; reviews 95 and 99, both approve; merge suite 4,418 passed, 5 skipped, 28 deselected (`_pkg/briefs/w8-HR3.fix1.log`).
- **Follow-ups:** backlog 106 (tests). Backlog 103 and 105 are closed. `pyright` is `NOT_RUN`.
- **Left of step 9:** the launcher needs facts about Hermes; the disposable root; live runs wait for R7 (Windows Sandbox); the exporter waits for R6 (its scope).
