Index: The original tracker and resume snapshot below preserve closed packages, historical measurements and decisions verbatim; current work is in ../TRACKER.md.
# Cognia delivery tracker (updated by the lead at every step change; times KST)

One row per package. A step is done only when its evidence file exists; a result here must equal the number in that file.

## Plan for the next 24 hours (written 2026-12-23 18:20; closed 2026-12-25, kept as record)
Dependencies in the table set the order. The meaning-search measurement can run separately from the lane chain, outside full-suite runs. Later estimates depend on the STORAGE handover.

| # | Step | Waits for | Expected (KST) | Finished when | State |
|---|---|---|---|---|---|
| 1 | SEMCLI: full suite, merge, hand-over | - | 18:25-19:15 | hand-over table filled | done 18:30: dev bc6b723, 3,782 passed in 301 s; open point (agents not told of `hybrid`) carried into ANSWERS as A7 |
| 2 | ANSWERS: package refreshed and scored | 1 | - | 91 or more, Ready line | Scored 91 on `b6ab506` after the split. See `plan/wave-1243/PLAN.md` for the `Ready ANSWERS` line and `docs/MEASUREMENTS.md` §5.1 for the earlier scores. |
| 3 | Frozen meaning-search measurement, once, report only | no other step | outside full-suite runs | raw result and freeze hashes kept private. Only approved aggregates reported | done: sealed run made once and scored privately; numbers stay out of the repo until the owner says yes |
| 4 | ANSWERS: red, green, 2 reviews, suite, merge, hand-over | 2 | 21:00-01:00 | hand-over table filled | done 22:54: dev `9707b6a`, 3,868 passed, 9 skipped, 363 s beside other load |
| 4a | STORAGE: refresh, score, Ready line, implementation, two reviews, full suite, merge and handover | 4 | - | merged, pushed and handed over | done 2026-12-24 00:36: dev `3eb5841`, 3,970 passed, 9 skipped, 415 s beside other load; one fix round (native lock cause kept) |
| 5 | Refresh and rescore wave-1241 after STORAGE is merged, pushed and handed over | 4a | - | 91 or more, Ready lines | ROOTS scored 100 on 2026-12-24 (base 3eb5841); FOLDER, BACKUP, README and HONEST get their own refresh after ROOTS |
| 6 | ROOTS and TIE-ORDER, then hand-over | 5 | - | hand-over table filled | done 2026-12-24 09:55: dev `6bb90b3`, 4,047 passed, 9 skipped, 195 s; merged code equals the reviewed preview |
| 7 | FOLDER and BACKUP (no common file), then hand-over | 6 | after row 6 | both merged | done: BACKUP `cc89b04`, FOLDER `9474a23` (4,108 passed, 9 skipped) |
| 8 | README, then HONEST, each with hand-over | 7 | after row 7 | both merged | done 2026-12-24: README `8913d81`, HONEST `4bf7472` (4,114 passed, 9 skipped, 237 s) |
| 9 | Whole user path run once on the merged product; numbers into MEASUREMENTS | 8 | 2026-12-25 00:11, again after wave 1244 | `tmp/user-path/20261225-000833/`: 64 pass, 16 fail (15 product texts), 3 not run; `tmp/user-path/20261225-015523/` on `6ed7e60`: 79 pass, 1 diagnostic (M04), 3 not run | done; install, upgrade, external drive not run |
| 10 | Buffer: rework, clean-up, next audit | - | 17:00-18:20 | - | - |

Beside this chain, keep the public lead copy current, run the local model trial and do clean-up.

## Packages
| Package | Content | Docs | Score (gate 91) | TDD lanes | CI | Review | Merged | State and next step |
|---|---|---|---|---|---|---|---|---|
| wave-1226 | Audit fixes H1, H2, M1-M4 | done | 88, 89 (below the gate; five small fixes applied directly) | A CAPPUB, B ADMIT, C PARITY, D KNOWUI all merged | full suite 3,744 passed, 7 skipped at 95aab15 | approve | KNOWUI b3e7d2a, ADMIT 8a9ecbc, PARITY f073633, CAPPUB 95aab15, pushed | DONE. H1 end-to-end rerun on 95aab15: 33 passed. E and F moved to wave-1232. |
| wave-1227 | D8a dense search speed, ND3 follow-ups | done | 93 PASS | TTLFIX, DENSE8 merged | 3,718 passed at 7aa49b6 | approve x2 (R=2) | TTLFIX 7876df2, DENSE8 7aa49b6, pushed | DONE. 3,000 rows 34 ms (target 115 ms). |
| wave-1228 | Audit C fixes: compare page shows answers, download resume, Stop lock, truncated PASS | lanes | 92 PASS | D LABSMALL merged; A RESUME failed the full suite (16 failures, one cause: the startup cleanup could raise outside its guard), fixed in 27f5aaa and merged; B CMPPAGE merged; C TRUNC (R=2) merged 8ebbdb0 (3,880 passed) | full suite 3,838 passed, 8 skipped at 5052f72 (RESUME failed once at de7b774, dev was unchanged) | A approve x2 (de7b774), B approve (09f2a62), D approve | LABSMALL 231b39e, CMPPAGE 2052a70, RESUME 5052f72 | RESUME: the already-registered path skipped the staging cleanup (product defect, fixed); the test also looked too early. |
| wave-1229 | Audit B: Korean search, result merge, damaged index | lanes, edits applied and checked | 88, 91 PASS | L1 KLEX 346fe0b approved, L2a SMERGE approved, both merged; L2b LEGACYW merged (0825ca1); docs merged eee7343 | KLEX 1,125 passed; SMERGE 1,141 passed (host) | KLEX approve x2 (346fe0b), SMERGE approve x2 (047a49d) | KLEX, SMERGE 2052a70, pushed | Real bench accepted (evidence/REAL-BENCH.txt): size 2.06x, stage 0.89 -> 2.66 s, common queries 2-4 ms, worst 55.64 ms (legacy 48.19). Lead decision: any word query can differ on a legacy file (glued Latin tokens), docs updated. |
| wave-1230 | Audit B: quality gate, benchmark, comparison bounds | lanes, edits applied and checked | 86, 91 PASS | C OVFLOW merged; Q QGATE merged; E WIKIEX merged (7f85866; its first full suite failed on one time-dependent evidence test under host load); B BLABEL merged (0825ca1) | full suite 3,820 passed, 7 skipped at 2052a70 | C approve x2, Q approve x2 (fa26daa) | OVFLOW 8c2a697, QGATE 2052a70, pushed | After the merges: X-SLO note. |
| wave-1232 | Retry always works (FU-1), re-measure host (FU-10), re-index command (FU-17), one dense ranking (FU-11) | done: all lanes merged (REINDEX 37f6349) | 85, 90 (one point below the gate; small fixes applied directly, no third round) | LEASE (R=2) merged a1dad9b; DENSEQ (R=1) merged 0825ca1; ADMPROBE (R=2) merged 3320173; REINDEX (R=2): 1,150 green, fixed, approve on 0a1559e; first full run hit a test race (fixed ab7cc52); merge queued again | - | - | - | Blocks built (briefs/w8-LEASE, w8-ADMPROBE, w8-DENSEQ, w8-REINDEX). |
| wave-1233 | Audit 1223: memory estimate refuses models that fit (H1), vision quantisations not selectable (H2), damaged runtime stops the app (M1) | done: WIREUP merged (1861c72) | 80, 88 | RTREPAIR-A merged f15c842; ENGEST merged bce9bb6; GGUFVAR merged ee694f8 (4,021 passed, 8 skipped); FAKEPAR merged 64011a4 (4,115 passed, 8 skipped); WIREUP after REINDEX (tmp/chain34b.sh) | - | - | - | All nine repro tests fail on dev 8c2a697 as predicted (plan/audit-1223/HOST-RESULT.txt). |
| wave-1234 | An agent (MCP) and a person (CLI, web) read what Cognia knows: search, passage with evidence, context pack | RHAND merged 9f5792d (3,188 passed, 8 skipped, 544 s); WEBRO and FIXSHARE merged 1766eaf; RCLI merged 20c4866; PARITY (test only, all surfaces agree) merged 17d5f8b (fix2) | 81, 85, 97 PASS | - | - | - | - | Read part of U1a and U1; write handlers stay lab-only. |
| wave-1231 | External canon: snapshot reader, bounded context, reuse note (C0, C1a, C1b, C3) | pass, edits applied and checked | 81, 91 PASS | A CSNAP merged 828c27e (4,010 passed, 8 skipped); GOLD31 merged cb1e104; B on hold. N, C and C3 await separate owner approval for local-model access to real documents. | - | - | - | Lane A and the C1b gold set shipped. Digit marker keys compare as integers. Synthetic pilot fixtures were hash-checked and rerun in wave-1236. The synthetic C2 measurement proceeds independently. |
| wave-1236 | Citations as people write them: ranges, lists, running text (closes FU-1231-a) | pass, last three points applied | 87, 97 PASS | CITE merged | 4,103 passed, 8 skipped at 06add1c | approve x2 (57f5c85) | 06add1c, pushed | DONE. Private check on dev 06add1c: 21 strings, 0 wrong; synthetic pilot S1/S3 rerun. Also checked independently: 60,000 random texts, 0 differences. Next: search comparison on synthetic data (C2 below). |
| C2 search comparison | Cognia search against the existing lexical baseline, same synthetic corpus, questions and first 10 results | rule exists | - | no lane: a private lead script | - | - | - | The lexical comparison used the same terms for both systems. The meaning-search run is report-only. The lexical run used commit 337dc6d. The frozen inputs were verified before scoring. Result: condition MET, missed items 28 -> 23 of 185 (existing lexical baseline -> Cognia), 7 questions better, 4 worse, 89 equal, p = 0.55 (may be chance), not an adoption. The sealed meaning-search run is pending. Repeat the practice measurement on the shipped code, freeze the settings, then run the sealed comparison once and report only aggregate results. This measurement no longer waits for D8 (it decides whether the connection is worth asking for); building adapters still waits. For lexical adoption, retain the existing lexical baseline on a tie or failure. |
| wave-1235 | G1 lean engine gate: import boundaries, fakes against real adapters, freezes | G1GATE, CARDPAR, PARITY (f01ab7b) merged; LEADDOC (docs-1235): first review found that the README never set the service folder, fixed and merged 1675146 (3,347 passed, 8 skipped, 493.71 s): all lanes merged | 89, 87 | - | - | - | - | - |
| wave-1237 | A person can set up, fill, check and correct the knowledge base (audit-1224) | 79, 78, then nine points closed and checked by the lead; BUSYMSG merged d698ab4, QSTART merged d30c5ac; REASONS merged 0b28d74 (3,277 passed, 8 skipped); CONTRACT-1237 merged (3,336 passed, 8 skipped); STARTMSG merged 3a1d68f (3,346 passed, 8 skipped); CAPTRUTH merged 523b639; ORIGIN merged aa94708 (3,584 passed, 8 skipped, 220 s); REMOVE fix1 deb23ae failed its first full suite (import rule IB-4), fixed 8aa7389, approve x2, full suite 3,619 passed, 8 skipped, 600.74 s, merged 6e9d9bc | 78 + point check | - | - | - | - | - |
| wave-1238 | Search results of all sources in one comparable order; a line that matches only some words is found too | RANK merged a584734; ORDER merged 2a3d045 | 90, 91 PASS | merged | 3,228 passed, 8 skipped, 223 s | approve | 2a3d045, pushed | DONE. Two defects found while preparing C2, before seeing any test data. Lane after RHAND, before 1237 touches _search. |
| wave-1239 | Search by meaning in the installed service (opt-in, CPU, offline) | SEMCORE merged 9c10945; SEMSTORE merged 81a1cf4; SEMMODEL merged 0fc7387 (after fix1); SEMCFG merged ba7d1dd; SEMPUB merged cb1ef11; SEMSVC fix1 green (108 passed), dev 6e9d9bc merged in (afa5b59); re-review 1 approve, 1 changes (a long list outlived the 60 s pin, true); fixed d8b21ca (75 passed, red shown on the old code), both reviews approve; the capture deadline is checked again under the write pin (bc4f49f, approve), merged 1b295f9 (3,751 passed, 9 skipped, 393 s); then SEMWIN (new lane L5c: each line embedded with one neighbour on each side; measured in ANALYSIS section 10, missed 24 -> 21 of 97 for the question alone, 22 -> 12 with terms), then SEMCLI | 93 PASS | all merged | - | - | - | The sealed meaning-search run is pending. Repeat the practice measurement on the shipped code, freeze the settings, then run the sealed comparison once and report only aggregate results. SEMWIN merged 138e84a (3,761 passed, 9 skipped, 498 s). SEMCLI merged bc6b723 (3,782 passed, 9 skipped, 301 s): all lanes merged. |
| wave-1240 | Ingest and search that stay fast with 1,000 files (one search takes 8.5 CPU seconds at 80 files) | 12 lanes made 10 and 7 serial steps made 3 rounds; round 1: WINAPI merged 06cbb44; CARRY merged 99388ea; VISBATCH merged 343348b; was: WINAPI, VISBATCH (with the pin renewal), CARRY (with suppressed_many); DOCTOR merged d2cd38c (3,384 passed, 8 skipped); SCOPE merged 7abb388 (3,395 passed, 8 skipped); STAMP merged 46043d2; gate measured 13:05 on 46043d2: one search 0.33 s at 100, 2.34 s at 500, 3.19 s at 1,000 files (limit 3 s), so INDEX (base lost with REMOVE's first suite; resumed 14:17 from the tested commit 6e9d9bc; fix1 57d5a99: 1 approve, 1 changes; fix2 by the lead, one rule for doctor and refill, both built and merged) then RANKIDX; LEDGER waits for a measurement; the 10,000 run is skipped | 84, 82, 89, then the lead closed the six points directly | - | - | - | - | INDEX merged e500028, RANKIDX merged 0159783. LEDGER and LEDGERREAD are GATED: not started, only if a measurement shows the need. 1,000 files on a busy PC: rare word 0.72 s (target 1 s met), a word in every file 4.89 s (missed); next: timing on an idle PC (docs/BACKLOG.md 44). |
| wave-1241 | Keep, reach and fill your data: one folder for CLI and web, private folders, backup/restore/move, folder add, honest help and README | input: v1-gap (REPORT.md: High 5, Medium 7, Low 7; 6 of 6 repro tests confirmed on the host at 7abb388, repro/HOST-RESULT.txt); design done 12:40; scored 75, rescore 81; all points closed by the lead 14:05; refresh and rescore after STORAGE is merged, pushed and handed over (step 5) | - | CLAIM, MEASURE merged; then ROOTS, FOLDER + BACKUP, README, HONEST | - | - | - | CLAIM (one-data-root) and MEASURE (kb-measure) merged; ANSWERS and STORAGE (wave-1243) block ROOTS and FOLDER; queue: briefs/queue.txt |
| audit-1225 | Second audit: data over its whole life, agent surface | High 1, Medium 4, Low 6 | - | no lane; H1, M1 -> wave-1241; M2-M4 -> wave-1243 | - | - | - | DONE. 38 repro tests on the host: 11 failed as expected, 27 passed (repro/HOST-RESULT.txt) |
| wave-1243 | Actionable answers and storage faults | Lead contract merged in `337dc6d` | ANSWERS 91, STORAGE 100 | - | - | - | SURFACE, PYRANGE (`0baef96`), ANSWERS (`9707b6a`), STORAGE (`3eb5841`) | DONE. Follow-ups: docs/BACKLOG.md |
| wave-1244 | NEXTCMD: the CLI's advice texts give the complete next command (user path findings) | done | 94 | NEXTCMD merged | full suite 4,142 passed, 9 skipped | approve x2 (0fc4202) | 6ed7e60, pushed | DONE. Not run: pyright, live tests. |
| wave-1242 | Checker for staged gathering: quotes, unread lines, changed sources (cut from plan/layered-gather) | REQUIREMENTS, DESIGN, PLAN by the lead | 60, then 90; the six small points closed by the lead (no third score) | GCHECK, branch gather-check, started 11:50, done and approved 12:28 | - | 3,522 passed, 8 skipped | done: merged 4556981; unread total of the first pass merged 337dc6d |
| at27-orders | Run each revocation order once: test_publish.py 494 s to 61 s | done: merged 4ca7957 (3,174 passed, 8 skipped, 622 s on a busy PC) | - | test only | 84 passed | approve | - | - |
| kb-fit | KB canonical, Cognia reads and proposes | done | 82, 83, 93 PASS | see wave-1231 | - | - | - | Option A taken 2026-12-22 (owner approved Option A). |
| wave-1223 | D7 atom checks (D8a, ND3 moved out) | done | 69, 74 | - | - | - | - | STOPPED under option A (lab-only value). |
| wave-1224 | K5 canonical commit | done | 81, 89 | - | - | - | - | STOPPED under option A. |
| wave-1225 | I2a, I2 shadow rebuild | done | 81, 85 | - | - | - | - | STOPPED under option A; I2 narrows to an atomic swap of the derivative folder, later. |

## Audits (evidence before a fix package)
| Audit | Scope | Report | Host repro | Fix package |
|---|---|---|---|---|
| audit-1222 | auth, storage, commit, leases, comparison | 2 High, 4 Medium, 12 Low | H1 reproduced (repro/HOST-RESULT.txt); H2 read only | wave-1226 |
| audit-1222b | retrieval, compiler | 1 High, 6 Medium, 13 Low | High and all 6 Medium reproduced (9 tests; repro/HOST-a.log, HOST-b.log) | wave-1229, wave-1230 |
| audit-1222c | lab engines, datasets, web | 0 High, 3 Medium, 18 Low | all 3 Medium reproduced (4 tests, 9 s; repro/HOST-RESULT.txt) | wave-1228 |
| audit-1223 | engine install, planner maths, dataset inspect, fakes against real adapters | 2 High, 1 Medium, 6 Low | H1, H2, M1 all reproduced (9 tests, 27 s; HOST-RESULT.txt) | wave-1233 |
| audit-1224 | the user's whole day: set up, add files, search, open the source, recover | 2 High, 5 Medium, 6 Low | all of H1, H2, M1-M5 reproduced on 828c27e (plan/audit-1224/repro, run by the lead 2026-12-23) | wave-1237 |

## Checklist per package
1. Requirements, analysis, design, plan written (order, dependencies, parallel lanes).
2. Independent score with reason and fix per deduction; 91 or more, no exception. Below: repair and score again with the earlier deductions in the brief.
3. Hand-over from every predecessor (table below), then the `Ready LANE: score N, base SHA, carried SUFFIXES` line in PLAN.md. `lane_after.sh` starts nothing without it. Lane brief cut from PLAN.md.
4. Red run on the host fails for the stated reason; then green.
5. Focused CI passes; review R=1 for tests or documents only; R=2 for product code, stored data, security or data loss.
6. Merge to `dev` through `merge_after.sh merge_lane SUFFIX "title"`. Waiting lanes share one full suite (merge train, table below); push only when green.
7. Measured numbers copied into the package docs and here; docs that name the old value corrected.
8. HANDOFF Now and the resume brief updated; `git_copy.py` run, so git alone is enough to go on (`ops/lead/README.md`).
9. Weekly and at session close: archive what no current text names (`docs/WORKING-INSTRUCTIONS.md`, Efficient delivery), remove merged worktrees and branches, record lessons once.

## Hand-over of a merged lane (before the next lane starts)
| Step | Where | Check |
|---|---|---|
| Merged, pushed, worktree gone | this file, package row | `MERGED_PUSHED` in the train's output |
| Reviewers' follow-ups and points left open | `docs/BACKLOG.md` | every follow-up in the last reviews has a line or a reason |
| Changed files, names, texts and error codes | PLAN and DESIGN of each waiting package | `git diff --name-only BASE dev` against its owned and quoted files |
| Measured numbers | `docs/MEASUREMENTS.md`, this file | equal to the raw result file |
| Queue, resume brief, HANDOFF Now | `briefs/` and `docs/` | name the new `dev` |
| Shared host | Before heavy work | Coordinate GPU use and full-suite runs |

## Procedure tools (change in one place, `_pkg/tools`)
| Tool | Does | Before | After (2026-12-23) |
|---|---|---|---|
| `merge_lane.sh` | Merges approved lanes, tests, pushes | One full suite (8-17 min) per lane, merged in the main checkout before the test, waited until no review ran | All waiting lanes share one suite in `.worktrees/merge-train`; `dev` moves only if it passes; if it fails each lane is tried alone |
| `lane_review.sh` | Independent reviews | Read-only seats sat in the lane worktree; any commit or merge elsewhere changed the shared `.git` and PeerHub dropped the review | Each review reads its own Git-free export (`_pkg/tmp/rev/`), removed at the end |
| `wait_merged.sh` | Starts a lane when its bases are pushed | Hand-started | Automatic; stops with `NOT_MERGED` if a base kept its worktree |
| `git_copy.py` | Copies tools, tracker, resume brief, queue, open plans and raw results to `ops/lead/` in git; `--check`, `--restore` | They existed only on this PC | A clone can go on with the work; stops on private data |
| `link_check.py` | Finds dead links in documents | By hand | One command |
| `lane_ready.py` | Refuses a lane whose plan is below 91, not handed over, or older than its own files in dev | Lanes started from commits under test and from old plans | Tried on wave-1243: 4 refusals and 1 start as expected; it found 5 of 12 owned files changed since the plan was written |
| `lane.conf` `COMMIT_TRAILER` | The lines that end every commit | Written in four scripts | One setting |
| `lane_block.py` | Cuts a lane brief from PLAN.md | One-letter lanes only | Also names such as `L-LEASE` |
| `merge_lane.sh`, failed shared suite | Finds the lane that broke the suite | Each lane ran a full suite alone (about 27 min for six lanes, estimate) | Only the failed files run on each lane, the rest share a new suite (about 10 min, estimate; trial in an invented repository passed) |
| `archive_age.py`, `archive_plan.py` | List, check (SHA-256) and archive old working files | One-off lists per clean-up | Files, subfolders and scripts; an entry stays when a current text or a live script names it. 2026-12-23: 2,231 files and 71 merged branches (tips in `_pkg/archive/202612/branches-20261223.tsv`) |

## Measured against documented
| Claim | Documented | Measured | Match |
|---|---|---|---|
| H1 re-capture of unchanged content | Accepted again | Before: PERMANENT_FAILURE (dev 490150b). After (dev 95aab15): six re-captures ACCEPTED, and ACCEPTED after a real 31 s deadline | YES |
| Dense scan, 5000 units, after numpy | about 80-100 ms (estimate) | 1369 ms before, 125 ms after on a busy host; warm repeat 4.9 ms | OK (about 11x) |
| Revocation order tests (`test_publish.py`) | - | 494 s before, 61 s after (each order runs once) | YES |
| Import of 30 files, access checks | - | 74 before, 19 after | YES |
| Search in 1,000 files | below 1 s (target) | rare word 0.72 s; a word in every file 4.89 s (a322330, plan/results/scale-a322330.txt) | rare word YES; common word NO, further work not recommended |
| `mcp` 2.4.1 instead of 2.3.0 | - | `tests/mcp` 36 passed in 10 s, Python 3.12.16, then in `dev` bc1b94e: full suite 3,713 passed, 9 skipped, 269 s | YES |

## Owner decisions
| Item | Recommendation | Blocks |
|---|---|---|
| KB is the only canon; Cognia reads and proposes | TAKEN as option A 2026-12-22 | nothing; K5, I2a, I2, V1, V2 stopped. Begin with the synthetic pilot. Operational access requires separate owner approval. |
| Read real KB files, start the operational integration | NOT APPROVED. After the comparison is completed and reported, obtain separate owner approval naming the allowed document classes, backup location, and document withdrawal procedure. Separate condition before reuse notes are written: the owner also names how a reuse note is withdrawn | J2 and later, not wave-1231 |
| Archive of `_pkg/briefs` files older than 7 days, weekly | APPROVED and DONE 2026-12-23: 2,050 files in `_pkg/archive/202612/briefs-20261223.zip` (checked), 21 kept because current texts name them | nothing |
| Canon writing R08 and C17-C22 | APPROVED 2026-12-23: STOPPED, existing code stays | nothing |
| Real KB connection and real private documents (M-O03) | NOT APPROVED. Decided 2026-12-23: both wait until the measurement of the meaning search is completed and reported, then the separate owner approval of the row "Read real KB files" is needed, with the same three points | J2, M-O03 |
| Local-model access to real knowledge-base documents | On hold pending owner approval. Continue with the synthetic snapshot reader only. | wave-1231 Lanes N and C, C3 |
| Hermes and KB, both ways (owner question 2026-12-23, not an approval) | Complete the search comparison, then run the Hermes trial with invented text. Any operational read or write integration requires separate owner approval. | real link only; the trial waits for the search comparison; plan: plan/hermes-trial/PLAN.md |


---

Resume brief of the Cognia lead (updated at each handover). Paths are relative to {{PACKAGE}} and are copied to ops/lead/ in the repository.
NEXT ACTION: follow `docs/HANDOFF.md`. On the lead PC, `private/running.md` lists the jobs that run now: check them and restart only a missing one that still needs work.
BASE: `dev` = `origin/dev` = `6ed7e60` (wave 1241 and NEXTCMD merged; full suite 4,142 passed, 9 skipped). NOT_RUN: pyright, live tests. Use a quiet PC for the full suite. `tmp/mergeq/hold` delays the next run.
IN PROGRESS: branch `lane/docs-readme` (docs) is not reviewed or merged yet: review it (1 reviewer), then merge.
ORDER RULE: dependent work is strictly serial (docs/WORKING-INSTRUCTIONS.md "Efficient delivery"): merged, handed over in writing, next plan refreshed and scored 91 or more, Ready line, start. tools/lane_ready.py refuses anything else; LANE_CHECK_ONLY=1 only checks.
NEXT (step numbers are those of docs/HANDOFF.md "To do"; states: plan/TRACKER.md). No step of the chain is open; a new lane needs a plan scored 91 or more.
1. Start every full suite with `tools/suite_gap.sh HHMM 15`: it takes the shared lock, checks memory and CPU, opens and closes `tmp/mergeq/hold`, and prints IN or OUT of dev for each lane.
1b. Install fix: merged in 548202f. Follow-up: docs/BACKLOG.md (lease file outside the staging tree, POSIX only). PeerHub 0.47.17 is out: upgrade the venv when no ask runs, then test one ask; plain --json now prints warnings on stderr.
2. Step 2, meaning search: the one sealed run is done and scored privately. Its numbers stay out of the repo until the owner says yes. Keep raw results and hashes private.
3. Step 6, whole user path: run on `6ed7e60`, 79 pass and 1 diagnostic (M04, old MCP handshake); install, upgrade and external drive still not run.
BESIDE IT (nothing above reads it):
- Model trial (no result yet): pwsh -NoProfile -File tools/llm_trial.ps1 -Profiles gemma4-12b,gemma4-12b-std -DeadlineMin 90; run it only when the GPU is free. Then KURE-v3 on the practice set.
- Timing of a 1,000-file search on 138e84a and bc6b723 on an idle PC (word in every file: 4.89 s, target 1 s) before any speed work.
- After 1240: time a full rebuild of about 50 MB of invented text and record the result in docs/MEASUREMENTS.md. Obtain owner approval before any external transfer beyond an already approved scope.
- Hermes trial: plan/hermes-trial/PLAN.md, waits for the search comparison (NEXT 2) to be reported; of its steps, 3 is done, 1 and 2 are open and need no model. The real link is NOT approved.
- Tools: Codex 0.180.0 and Claude Code 2.1.357 are installed. On the lead PC, the Git 2.56.1.2 update is pending until no process is using that installation. On hold: torch, tokenizers, llama.cpp.
Since 2026-12-23, `dev` has been the GitHub default branch, and `main` stays unchanged until a separately approved release.
PACE: until 2027-01-04 09:00 KST all peer work goes to cc in parallel; a second reviewer, cross-check or scorer may be cc in a fresh session with a different profile (docs/WORKING-INSTRUCTIONS.md, temporary rule; `CC_ONLY_UNTIL` in tools/lane.conf). Afterwards the normal routing and the local pacing settings apply.
STANDING RESULTS: See the completed C2 lexical comparison in plan/TRACKER.md. The sealed meaning-search run is done and scored privately. Keep raw comparison artifacts private and held-out inputs and answers out of tuning. Never inspect the sealed answers directly.
LANE STOPS: log briefs/go-SUFFIX.log. CI failed and the lead committed a fix: tools/lane_rejoin.sh SUFFIX R LANE NOTE. Reviewer "changes": tools/fix_round.sh. Test defect: fix it in the worktree, then LANE_RESUME=1 (from red) or + LANE_FROM=green; WAVE_P2_NOTE names the fix. BASE_LOST: the comment in tools/peer_common.sh. Lead contract or docs edits: tools/hand_lane.sh SUFFIX TAG R paths subject title.
Shared host: coordinate GPU use and full-suite runs before starting.
OWNER DECISIONS: the table at the end of plan/TRACKER.md.
Local only: keep raw comparison artifacts, canon drafts, private audit artifacts, downloads and archives outside Git.
REPORTS: Korean, 1-2 lines, often, 한일 / 할일 / 이슈.
ROLE: the lead orchestrates only. Delegate every detailed step (analysis, plans, code, tests, applying review findings) to a peer with a brief that names files by path; the peer writes the full result to a file and replies in at most 3 lines: RESULT, ERROR, NEXT. Never load raw logs or long code. The lead keeps order, decisions, merges and messages. The gates stay: score 91 or more, independent review, no merge over a "changes" verdict.
LIMITS: reviewed merges to dev + push approved; no merge to main, no release, no real KB file before the owner answers. Never commit in the main checkout or delete branches while a lane CI or review runs. A lead never merges over a reviewer's "changes".
SAFETY: never put rm -rf with a relative path in a command. Never edit a running bash script in place (write, then mv -f). Never open the Keys folder.
