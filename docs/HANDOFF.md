# Cognia handoff (canonical progress record)

Written 2026-12-23. This file, the documents it names and `ops/lead/` are enough to continue from a clone. Check Git for merged work and use "Now" and "To do" for current steps. The copied tracker and briefs may be older.

## Start from a clone

1. **Work on `dev`.** It is the default branch on GitHub, so a clone opens it (check with `git branch --show-current`). `main` still holds the first baseline of 2026-12-12 and an old copy of this file; it stays unchanged until a release.
2. Follow `ops/lead/README.md`: what to install, how to restore the lead's working files to `_pkg/`, what is not in Git and how to get it. In all documents `_pkg/X` is `ops/lead/X` in the clone.
3. Read "Now" and "To do" below, then `ops/lead/briefs/resume.txt` and `ops/lead/plan/TRACKER.md`.
4. Read `docs/WORKING-INSTRUCTIONS.md` before starting a lane, and `docs/LESSONS.md` before changing a rule or a tool.
5. Go on with the first open step of "To do". Do not ask again for what is approved in "State" and `docs/DECISIONS.md`.

## Now

- Code: `dev` includes the install fix at `548202f`. The full non-live suite had 3,789 passed and 9 skipped in 283 s. Not released.
- Wave 1243 was split. ANSWERS scored 91 on `b6ab506` and is in implementation on `lane/agent-answers`. The merge waits for a quiet PC.
- STORAGE follows ANSWERS. After the merge and handover, refresh STORAGE on the new `dev` and get its own score of at least 91 before starting it. The step 2 runner is written and its three controls passed.

## Done

One line per theme; lanes, scores, commits and test counts are in the tracker, measured results in `docs/MEASUREMENTS.md`.

| Theme | Waves | Result |
|---|---|---|
| Lab: install models and datasets, chat, compare | before 1226 | Built on `dev`; history in Git and `docs/DECISIONS.md` |
| Audit repairs | 1226 to 1230, 1232, 1233 | Repeated capture, hanging comparison, retry after failure, download resume, memory estimate, damaged runtime and damaged index repaired, with tests for the reproduced faults |
| Korean word search | 1229, 1238 | Nouns are found with particles attached; the results of all sources have one comparable order |
| Read-only access for people and agents | 1234, 1236 | CLI, web page and MCP return the same evidence; citations also as ranges and lists |
| Import and freeze gate | 1235 | Tests hold the engine boundaries and keep fakes equal to real adapters |
| Set up, fill, check and correct a knowledge base | 1237 | `cognia kb` commands with plain messages, also to remove and re-add a source |
| Search by meaning (opt-in, CPU, offline) | 1239 | Built and merged, with its commands. The one report-only measurement is still to do |
| Speed with 1,000 files | 1240 | Rare word 0.72 s (target 1 s met); a word in every file 4.89 s on a busy PC (missed) |
| Agent answers, first part | 1243 SURFACE, PYRANGE | Merged. ANSWERS is in implementation. STORAGE follows its handover. |
| Lab install | install-lease | If an already registered artifact’s lease is busy, a repeat install waits briefly for cleanup and can still return `BUSY` when that wait expires. If cleanup removes the lease folder between creation and opening, the installer retries. |
| One data folder, comparable numbers | 1241 CLAIM, MEASURE | Merged; five lanes are open |
| External canon reader and its gold set | 1231 CSNAP `828c27e`, GOLD31 `cb1e104` | Merged, synthetic snapshots only; the other lanes are on hold |
| Checker for staged gathering | 1242 | Merged |

## Why it is built this way

| Decision | Reason | Where |
|---|---|---|
| An external knowledge canon is the only authority; Cognia reads and proposes | Two authorities would drift apart. This stopped K5, I2a, I2, V1, V2, D7, R08 and C17 to C22 | `docs/DECISIONS.md`, "External canon", "Approved recommendations" |
| Meaning search uses `multilingual-e5-small`, one line with its neighbours (`near3-v1`), floor 0.82, equal-weight rank fusion | Fewer misses than one-line vectors on the open practice set, runs on CPU; rejected options are listed with their figures | `docs/DECISIONS.md`, "Search by meaning"; `docs/MEASUREMENTS.md` 1.1 and 6 |
| The sealed comparison set is run once, after the settings are frozen, and only reported | Tuning on it would make the result worthless | `ops/lead/plan/wave-1239/` |
| Dependent lanes run strictly one after another, and a plan needs 91 of 100 on the current `dev` | Plans written before an earlier lane was merged were out of date at their start (5 of 12 owned files had changed) and had to be rewritten | `docs/WORKING-INSTRUCTIONS.md`; enforced by `ops/lead/tools/lane_ready.py` |
| Two reviewers for product code, stored data and security, one for tests and documents | Review effort follows the damage a defect can do | `docs/WORKING-INSTRUCTIONS.md` |
| Waiting lanes share one full suite (merge train) | A full suite per lane made every lane wait for the others | tracker, "Procedure tools" |
| No more speed work before a timing on an idle PC | The missed figure was measured while the PC was busy | `docs/BACKLOG.md` 44 |

## Open issues

1. **Agents are not told of `hybrid`.** The MCP tool list never offers this search mode, although the service answers it when a model is configured. It is requirement A7 of ANSWERS. On the command line the mode is called `meaning`.
2. **wave-1241 plan at 81.** Nine deductions in `ops/lead/plan/wave-1241-score/wave-1241-rescore.md`; the largest: `kb backup` as designed fails on an ordinary external drive. The lead changed the plan for them, but no scorer has checked it.
3. **Common-word search misses its target** (4.89 s at 1,000 files, `docs/BACKLOG.md` 44).
4. **`README.md` is behind the code**, for example it says "Not yet: embeddings". Lane README of wave-1241 rewrites it.
5. Smaller reviewer follow-ups: `docs/BACKLOG.md`. Not measured yet: `docs/MEASUREMENTS.md` section 8.

Waiting for the owner; nothing in "To do" needs these answers:

| Item | Recommendation |
|---|---|
| Reading or importing real knowledge-base files, private documents (M-O03) | NOT approved. Needs an explicit yes, after the comparison in step 2 has been completed and reported; the yes must name the allowed classes, the backup place and the way to withdraw a document |
| Local-model access to real knowledge-base documents | On hold pending owner approval |

## To do

Strict order: a step starts when the step it waits for is merged and handed over (tracker, "Hand-over of a merged lane"). The times in the tracker are estimates; the order counts.

| # | Step | Waits for | Done when |
|---|---|---|---|
| 1 | Recover or restart wave-1243 ANSWERS using step 5 in [the lead setup guide](../ops/lead/README.md#continue-on-another-pc-or-after-a-loss). If it still needs to merge, get two approvals and pass the full merge suite on a quiet PC. | - | Merged, pushed and handed over |
| 2 | Meaning search: measure the shipped search on the practice set, freeze, run the sealed set once, only report | no other step, but no full suite at the same time; needs inputs from the owner (note below) | Raw results kept, freeze hashes recorded before the sealed run, report to the owner and record only approved aggregates in `docs/MEASUREMENTS.md` |
| 3 | Refresh wave-1243 STORAGE on the ANSWERS merge. Give STORAGE a separate queue block that waits for `agent-answers`. After its independent score of at least 91 and its own `Ready` line, check the block with `LANE_CHECK_ONLY=1`, implement, get two approvals and pass the full merge suite. | 1 | Merged, pushed and handed over |
| 4 | Refresh and rescore wave-1241 on the `dev` that includes STORAGE. Check the nine deductions. | 3 | 91 or more, `Ready` lines |
| 5 | Lanes ROOTS, then FOLDER and BACKUP together, then README, then HONEST | 4 | Each merged and handed over |
| 6 | Walk the whole user path once on the merged product, as in `ops/lead/plan/wave-1241/DESIGN.md` section 7 (new, disposable, invented folders only) | 5 | Every row of its pass table met; raw result kept, figures in `docs/MEASUREMENTS.md`. Without an external drive that one row is `NOT_RUN`: the step is done, and "backup on an external drive: not checked" stays in State as an open check |

Beside this chain, whenever the PC is free: the idle-PC timing of the 1,000-file search, a rebuild timing with about 50 MB of invented text, the local model trial (script only on the lead's PC). The Hermes trial (`ops/lead/plan/hermes-trial/PLAN.md`) waits for the comparison in step 2; of its steps, 3 is done, 1 and 2 are open.

### Notes to the steps

**Step 2, runner written, three controls passed.** Keep `semantic_bench.py` for sweeps on practice data. The runner takes a set folder, an output folder and a settings file, and uses only shipped commands in a new, empty service: `cognia kb ingest` for each document, `cognia kb embed`, `cognia kb search --mode meaning` for each question; it writes the hits and a file with commit, hashes of script, settings and inputs, warnings and times, and stops at any status that is not complete.
A complete status is not enough: without a model or vectors the search answers with word hits only. So the run counts only if
- `kb embed` reports `failed` empty and `remaining` 0 before the first question; `skipped` is recorded and explained;
- every answer has `coverage.routing` = `sem.<first 12 characters of the model fingerprint>.f820` (the 820 is the floor 0.82) and an empty `coverage.missing`;
- no answer has the warning `LEXICAL_ONLY` or `CHANNEL_UNAVAILABLE`.

Otherwise stop, keep the output as a failed run and do not report a figure. Prove the stop first, with two control runs on an invented fixture, each in its own disposable service: (a) no model pin from the start: the run stops at `kb embed`; (b) embed with the pin, take the pin out of that service, then `kb search --mode meaning`: the search answers with word hits, and the same function that judges the answers of the real run must reject it. Run (a) alone proves nothing about that function, because no answer is ever judged.
The service config needs `semantic_profile = "e5-small"`, the data root needs the model pin `qw2/pins/e5-small.json`. The lead's `run_cognia.py` does all this for the word search.
Start with the open practice set and pinned model files. The existing word-search runner is optional. Compare the practice results with `docs/MEASUREMENTS.md` §1.1, then freeze the commit, runner and settings. Record the hashes before requesting the owner-supplied scorer and access for the one sealed run. Keep the raw results and hashes private. Publish only owner-approved aggregates.

## State (max 5 lines)

- Source of truth for merges: Git and merge receipts. Suite counts and times are in `docs/MEASUREMENTS.md`.
- The browser walkthrough time is pending. X-REVIEWER: peers substitute provisionally (DECISIONS.md 2026-12-21).
- Flow: `_pkg/tools/lane.conf`, `lane_go.sh`, `fix_round.sh`, `lane_reseat.sh`; tests run through `pt_shards.py` (parallel shards). Do not run a full suite while a reviewer starts: a CPU at 100% fails its start check. R=1 for tests and documents; R=2 for product code, stored data, security or data loss.
- Grants: reviewed lane merges to `dev` and push are approved; `main`, releases, real data and every transfer to the outside (also measurement results, beyond a scope already approved) need owner approval. PROVISIONAL safety decisions stay synthetic-only.
- External canon: read and propose only (DECISIONS.md 2026-12-23). K5, I2a, I2, V1, V2 and D7 are stopped.

## Who reads what

| Role | Start | Work and checkpoints | Close |
|---|---|---|---|
| Lead | Now and State above, then the resume brief | `docs/WORKING-INSTRUCTIONS.md` (delivery gate, efficient delivery, temporary rules); tracker, "Checklist per package" | Update the tracker, Now and the resume brief. Record lessons and measured results, prepare the PeerHub issue, follow the clean-up rule in Efficient delivery, then refresh the copy in git (`_pkg/tools/git_copy.py`) |
| Planner, scorer | The ask, the design files it names, the delivery gate in `docs/WORKING-INSTRUCTIONS.md` | The planner checks the package against `_pkg/tools/design_selfcheck.md`; an independent scorer applies the gate in one pass | Planner: requirements, analysis, design and plan. Scorer: the score, with a reason and a concrete fix per deduction |
| Implementer | The lane brief, `AGENTS.md` | COMMON and the relevant cases of `docs/WORKING-INSTRUCTIONS.md`; the phase and the tests that the brief names | Reply format in `AGENTS.md`; no Git writes |
| Reviewer | The review brief, `AGENTS.md` | COMMON and the relevant cases of `docs/WORKING-INSTRUCTIONS.md`; the exact revision and evidence in scope, realistic paths only | Reply format in `AGENTS.md`: verdict, severity, file:line, impact and fix, checks not run |

Every role can propose a rule or tool change in its reply. The lead decides within existing grants, updates the canonical rule or tool, and records it as Efficient delivery says.

## Older entries

Earlier public Cognia decisions and measurements are summarized in docs/DECISIONS.md and docs/MEASUREMENTS.md.
