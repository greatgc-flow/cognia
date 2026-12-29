VERDICT: changes
SCORE: 81/100

# Review P2: read-only Hermes link after fix round 1 (2026-12-30, `dev` `932e4ed`)

The fix round closed the causes of almost all 16 findings, and the pass clauses with their coverage index are a large gain. What blocks now comes mostly from the new parts: the measurement kit cannot be written from its block, its administrator code is never exercised before the owner runs it, and parallel lanes meet at formats that nothing defines.

## The 16 earlier findings

| Finding | Status | Note |
|---|---|---|
| P1-F1 replacement without a lane | closed | `lifecycle.py`, HL3B-1 to 8. New gap N3. |
| P1-F2 linked account not shut out | closed | R12, deny entries, M0, HL3B-15. Kit gaps in N1, N2. |
| P1-F3 no lane for the Hermes setup | partly | Profile and runtime have an owner; the Hermes interface they need is in no block (N5). Copies in `runtime/` instead of checkout plus venv: better, because the venv's base Python would be closed. Whether a copied Python runs is only measured at M1. |
| P1-F4 reply side, deadline, link error | closed | `reply.py`, four outcomes, HL3-7 to 9, 14, 15. |
| P1-F5 server end, one session per question | partly | `server.json` with a process wait instead of a mutex is at least as good: it sees a crash and refuses a second start. How the server learns the session folder is not said (N4). |
| P1-F6 cheap stop too late | partly | M0 is first and needs only the kit. Its content does not reach the kit writer (N1). Moving the restart probe to M1 is acceptable, since each question gets its own Job. |
| P1-F7 checks without a test | closed | HL3B-11 to 15, HL3-4, 5. One weak oracle remains (N7). |
| P1-F8 who acts | closed | DESIGN table "Who", Runs on the PC. |
| P1-F9 request not answerable alone | closed | Format checked against `canon_snapshot.py`. |
| P1-F10 constants and blocks | closed | Product constants with equality tests, contract symbols named. Other shared formats in N4. |
| AG-F1 lifecycle | closed | As P1-F1. |
| AG-F2 Q2, Q4, Q5 not in the plan | closed | DESIGN and HL4 row Start. |
| AG-F3 allowlist not exact | closed | DESIGN 4, HL2-5, Repository limits. |
| AG-F4 stale HL3 text, host tests, `cwd` | closed | |
| AG-F5 wheel probe | closed | HL0-1. |
| AG-F6 request flag and self-containment | closed | |

## New findings

Paths without a folder are in `_pkg/plan/hermes-link/`.

### N1. High. The kit lane cannot be written from its block (-4)
- Where: `PLAN.md:52` ("Step M0 says what they do on the PC"), `PLAN.md:203`; `_pkg/briefs/w9-HLM.block.txt`.
- Problem: `lane_block.py` puts the lane section, REQUIREMENTS and DESIGN into a block. The M0 row sits under "Runs on the PC", so it is not there. The writer never sees the loopback check, the non-loopback target, the child process, the canary files, the 5-second limit, the two probe runs or what `STOP` means. The row itself also leaves open: which numeric target (a connection leaves this PC, and it is not a parameter), who listens on loopback, where the link root and account name come from, where the canaries are planted (planting them "on every closed place" would write into the knowledge base or keys folders), which values the host receipt holds, and how the probe script reaches a folder the account can read.
- Impact: the first deliverable and the cheapest stop is guessed by a writer who knows nothing else, then run with administrator rights.
- Fix: move the M0 specification into the HLM section (or DESIGN): parameter list (link root, account name, probe targets, closed folders), ordered actions including copying the probe, reading list with limits, verdict codes, receipt fields. Canaries go only into folders the script creates or the owner names for that purpose, appear in `-Plan` and are removed by `-Undo`.

### N2. High. The administrator code is never exercised, and one test contradicts the lane limit (-3)
- Where: `PLAN.md:53`, `:57-59`.
- Problem: the limit says no lane or test runs `-Apply`; HLM-2 (`test_apply_without_administrator_changes_nothing`) has to. In an elevated test shell a faulty guard would create an account and rewrite access on data drives. All other tests read only `-Plan` output, so `-Apply` and `-Undo` can differ from the printed plan and stay green; HLM-3 compares the script's own two lists. Partial failure of `-Apply` and an account or folder that already exists are not covered, so `-Undo` could remove what it did not create.
- Impact: the first real execution of the code is the owner's administrator session.
- Fix: one table of actions, each with the exact command to do and undo, that `-Plan` prints and `-Apply`/`-Undo` execute. Tests run that loop with the executing function replaced by a recorder, including a failure in the middle and a pre-existing account. HLM-2 calls the administrator guard with an injected "not elevated" value and never the real `-Apply`.

### N3. High. After the first replacement nothing recreates `work/` with its access list (-2)
- Where: `DESIGN.md:41`, `:58-61`, `:68`; `PLAN.md:168`, `:170`.
- Problem: purge deletes `export/` and `work/`; install renames a new folder to `export/`; no step makes `work/` again. The launcher runs as the linked account, which may only read the link root's other folders, yet must create the marker and session folders in `work/`. The per-folder rights set by the setup are lost with the deleted folders. HL3B tests use temporary folders under one user, so none would notice.
- Impact: M1's replacement of A by B fails on the second start, or someone widens the rights on the link root.
- Fix: say that install creates `export/` and `work/` with the rights of the DESIGN table (operator inheritable full control, account read on `export/`, write on `work/`), or purge deletes only their content. Add one HL3B test comparing the access lists before and after a replacement.

### N4. High. Lanes that run in parallel share formats that nothing defines (-3)
- Where: `DESIGN.md:52`, `:58`, `:68`, `:73`; `PLAN.md:71`, `:104`, `:134`, `:161`.
- Problem: the contract defines export, record fields, limits, guard reasons and outcomes only. Undefined between writer and reader: the session marker's name and content (HL3 writes, HL3B reads), `server.json` keys (HL2, HL3), `evidence.jsonl` lines (HL2, HL3), how the launcher tells a refusal from a normal server end (exit code or file; HL3-7 depends on it), the host receipt (HLM writes, HL3B reads), and how the server gets the session folder. The profile is rendered once and bound by digest, so the folder cannot be a per-question argument in it; an environment value would have to pass through Hermes to its MCP server, which was not verified.
- Impact: each lane's tests pass against its own guess; the mismatch appears in HL4, which owns none of those files.
- Fix: add to HL0's contract `FILES` (names and keys of marker, `server.json`, evidence, receipt), `SERVER_EXIT` codes and the way the session folder reaches the server; require the HLM receipt to match it (HL0 and HLM run together, so fix the receipt keys in DESIGN).

### N5. Medium. The real Hermes interface is in no block (-2)
- Where: `PLAN.md:134`, `:160` ("Start from the profile settings that the Hermes trial proved"), `:173`; `DESIGN.md:68-69`.
- Problem: neither HL3 nor HL3B gets the trial's settings file, its keys, the command line or the output format, and no path to them. The trial passes the question with `-q` as an argument, while DESIGN says queries go through stdin. HL3 tests use stand-ins and HL3B-9 compares a renderer with a list the same writer makes. The trial also started a gateway on a home's first call and warmed it up; a new home per question was not tried.
- Impact: "exactly the listed settings" can be green with keys Hermes ignores. The first real contact is M1, after all six lanes.
- Fix: put an invented copy of the proved settings fragment, the exact command line and two sample output lines into HL0's contract or the HL3/HL3B rows. Cheaply add to M0 or right after it: one stand-alone one-shot Hermes call from a copied runtime.

### N6. Medium. Nothing builds M2's cases, and the runner has no home (-2)
- Where: `PLAN.md:71`, `:185-188`, `:204-214`.
- Problem: M2 needs an invented snapshot export holding the facts of 11 cases and the three injection entries, with allowlist, binding and questions. HL0 builds only A and B; the trial's base was a folder for ingest, not a snapshot; HL4 owns no fixture. The runner in `run/` is in no `Owned` list and in no block, so lane reviewers cannot "review it with this lane", and the linked account cannot reach the workspace to run it. The owner's "one command" is nowhere written.
- Impact: R8e, R9b and R9c rest on a run that cannot start as planned.
- Fix: give HL4 (or HL0) a fixture file for the 14 cases and the injection export with a test that they load. State what of the runner is copied into `runtime/`, who reviews it, and the owner's command.

### N7. Low. Oracles that can only pass or prove little (-1)
- `PLAN.md:192` HL4-1: a reader that always returns `STATE_UNREADABLE` passes. Require real values for the readings the probe showed to work unelevated.
- `PLAN.md:197` HL4-6: "outside `work/`" has no named scan roots; the planted file only has to lie where the observer looks. Name the roots (every place the linked account can write).
- `PLAN.md:126` HL2-18: `test_g1.py` checks that named tests exist, not that they are "the only way" to `synthetic: false`. Say so or drop the row.
- HLM-3 and HL3B-9: covered under N2 and N5.

### N8. Low. Order statements disagree (-1)
- `DESIGN.md:66` says the measurement comes "before the product lanes merge"; `PLAN.md:33` says no lane waits for the owner, and `lane_go.sh` merges by itself. The second launch command also makes HL2 wait for HLM, against "HL2 starts after HL0".
- Fix: drop the clause in DESIGN; launch HL2 after `hermes-contract` alone.

### N9. Low. The owner's part is not complete (-1)
- Where: `PLAN.md:13-18`.
- Problem: M0 needs the link root location, the account name and the outside address to probe, but location is asked only in Q2, "for the gate". Q5 does not say that writing the deny entry changes the access data of every inheriting file on drive D, knowledge base folders included. No exact command, script revision or `-Undo` moment is written for the owner.
- Fix: add one question (location and probe address, with defaults), extend Q5 by one sentence, and write the three commands (plan, apply, undo) with the merged revision.

## Weight on the added parts

**Coverage index.** Every clause has an entry and the generator's claim holds for those sampled: R2a, R3b, R4b, R4e, R5a, R5e, R6a, R6b, R6d, R7b, R7c, R8b, R8c, R8d, R9a, R9b, R9d, R11a, R12a, R12c. Sound: R4b/R4e (HL2-5, 6), R6a, R6d, R8d (HL3-4, 5), R9a, R11a. Weak: R7c (N7), R8c (N5), R12c (N2), R9b's model half and R8e (N6), R6b after a replacement (N3).

**Lanes.** The six blocks hold 39 `Owned:` lines with no duplicate. HL2, HL3 and HL3B do not overlap in files; `test_g1.py` belongs to HL2 and the other two only run it. Their overlap is in formats (N4).

**Order.** M0 is now the first stop and no lane waits for the owner. That is sound.

**Request to the maintainer.** Answerable alone, invented examples only, nothing private found. Its field and ID rules match the parser. It names a workspace folder, so keep it out of the public copy under `cognia/ops/lead/` or replace the path there.

**Weight.** The plan is heavier than an invented trial alone needs, but most of it is what the gate and the safety clauses ask. Can go without losing a clause: HL2-18; the record of step 5 in `DESIGN.md:62` (no clause or test asks for it; the M runs already write result files); HL3B-12's manifest check, if the runtime folder is read only for the account (R8c speaks of the profile). Keep the kit small: actions table, probe, verdict.

## Follow-ups (not scored)
- A folder on drive D with its own non-inheriting access list escapes the deny entry and is probed only if listed. `-Plan` could list such folders.
- Whether the unelevated operator can read the start time of another account's process (`SESSION_OPEN` versus dead) should be one M1 check.
- A closed place on the system drive outside user profiles has no deny entry.

## Checked
- Read: `STEP9-PREP.md`, `REQUIREMENTS.md`, `DESIGN.md`, `PLAN.md`, the request, `review-ag/REVIEW.md`, my `REVIEW-P1.md` as written, the lane parts of the HLM and HL4 blocks; parts of `canon_snapshot.py`, the trial's `build4.py` and `PLAN.md`, and (in the first check) `lane_block.py`, `lane_after.sh`, `lane_go.sh`, `test_g1.py`, `_windows_job.py`.
- Commands: `git log`, `git diff --stat ba45bc7 932e4ed` (only the tail of the list: lead records and tools), `grep`, `sed`, `ls`, `wc`, `sort | uniq -d` over the `Owned:` lines, `date`.
- Not opened: `review-ag2/`.

## NOT_RUN
- No test, lane, launch command, block generation, wheel build or coverage generator.
- No behavior of Hermes, the firewall, access lists, account creation or a copied Python was tried.
- HL0, HL2, HL3 and HL3B blocks: searched, not read line by line; their embedded REQUIREMENTS and DESIGN were not compared byte for byte with the files. `ANALYSIS.md` not reread. `git diff --stat ba45bc7 932e4ed -- src tests pyproject.toml` is empty, so product code is unchanged.
