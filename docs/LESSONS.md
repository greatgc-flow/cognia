# Lessons

What went wrong or cost time while building Cognia, and what to do instead. Rules that everyone must follow are in `docs/WORKING-INSTRUCTIONS.md`; this file gives the reason and the number behind them, and the smaller habits. Figures of the product are in `docs/MEASUREMENTS.md`. Add a row on the day the lesson appears.

## Reviews and peers (PeerHub)

| What happened | Do this |
|---|---|
| The owner was asked to approve the removal of a local model folder "if no run is planned"; the question did not say that a kept program and a trial runner use it. A look before the removal stopped it (2027-01-01) | Before asking for a removal, search who uses the target and put that into the question. |
| A dependency review blocked on a platform the lock had never supported; one look at the old lock settled it (2027-01-01) | Before repairing a compatibility finding, check whether the base version already has the fault. |
| The same hand-written chain (test a copy, install, mirror, check, commit) ran about six times in one evening (2027-01-01) | From the third repeat on, make it an option of an existing tool. The brief is `ops/lead/briefs/speed-plan.md`. |
| Read-only asks failed before they started (`time_limit`, 30 s snapshot limit) while a full suite used all CPU cores (3 cases, 2026-12-22) | Do not start a review while a full suite runs. If Git has many loose objects, run `git repack -d` |
| With PeerHub 0.47.13 any file change in the target folder, also `__pycache__`, made a finished review come back as `FAILED`; a commit in the main checkout did the same to every running review | Review a Git-free export (`lane_review.sh` does this). Run tests with `-B` and `-p no:cacheprovider`. Commit only while no review or lane check runs. Read the reason before calling a review failed |
| Resending on the same stream after a failed start ran the old prompt again (peerhub #1308) | Use a new stream name after a failed start |
| Codex 0.179.0 on Windows: elevated mode blocks outside network, unelevated mode leaves TCP open; local addresses are open in both | Do not assume that a cx run is offline |
| The cc sandbox refused pytest and ag read-only review failed preflight (peerhub #1218) | The host runs the tests (`lane_run.sh`). See [review permissions](../AGENTS.md#hard-rules) for a writable fallback |
| In a Windows cx ask all tests with `tmp_path` failed with WinError 5, and a real defect went unseen. The cause was our own brief: it passed `--basetemp`, which switches off the sandbox scratch that `tests/conftest.py` selects. Probe of 2027-01-01 on one file: 29 passed without the option, 29 errors with it | In a cx ask run Cognia tests without `--basetemp`. Before calling a check impossible in a sandbox, run one test both ways. |
| A review reply was refused when the score line included extra text | Specify the exact verdict and score lines in the brief, account for any required `REVIEW` binding, and ask for the full review in the reply below those lines. |
| A review was coloured by an earlier verdict | Hide earlier verdicts from each independent first-pass reviewer |
| The lead wanted to merge over a "changes" verdict by calling it a follow-up | Fix it and have the change checked, or ask the owner |
| Reviews asked for proof that existed but was missing from the packet (5 lanes) | Snapshot the smallest review scope and attach the comparison inputs, raw red run, control test names and open follow-ups |
| A start-up check asked each provider for the base rules without opening a file: a Claude subagent and ag had them, cx had none, because Codex reads no `AGENTS.md` from a folder outside Git (one run each, 2026-12-28) | The launchers put the path of the base rules on top of each query; with that line cx answered all four questions correctly |
| The largest deduction in the third review of the lead tools (56, 71, 82) was for a feature that a fix round had added; the runner for the release checks scored 48 and 51 until its scope was cut to install and upgrade, then 88 and 100 (2026-12-28) | Cut scope after two failing plan rounds. See the [current delivery gate](WORKING-INSTRUCTIONS.md#cognia-delivery-gate) |
| A valid approval counted as `changes` because its verdict line ended with two blanks; a text put on line 3 of a review query would have voided every approval, because the merge compares the brief from line 3 on (2026-12-28) | Read verdicts with trailing blanks removed. Launcher text belongs on lines 1 and 2; the self-test covers both |
| Every Codex ask on Windows left a `Modify` right for its sandbox on the folders named in `ASK_DIRS`, also outside our workspace (2026-12-28) | Copy the inputs into the ask's own folder; never name a folder of another project |

| A lane could not start its usual writer: one family waited at its pace limit, and PeerHub could not read the other's weekly quota because the reset date was printed with a year (peerhub #1453, 2026-12-29) | A session agent wrote phases 1 and 2 and handed them to the lane tools: `lane_go.sh` resumes from green only with uncommitted edits, `lane_complete.sh` runs the fix rounds |
| Over four review rounds of the Hermes link kit one reviewer kept finding new defects of the same classes (76, 79, 81, 85): an undo that reports done while something survives or removes something foreign, a missing, narrowed or unenforced reading that passes, state recomputed instead of recorded; each fix closed one instance (2026-12-30) | When a reviewer keeps finding new instances of the same classes, revise the design after the second round instead of fixing instances |
| Lenient approvals were hollow: in the same four rounds the other reviewer approved every time (96 to 98) while the stricter one found new defects (2026-12-30) | For plans and lanes the strictest reviewer decides readiness; a reviewer that approves every round is no second opinion |
| A plan fix by a model that also reviews leniently made the plan worse: readiness of the next lane fell from 90 to 76 (2026-12-30) | Choose plan writers by their results, not by free quota alone |
| The review evidence of a lane named the wrong implementer profile, passed as for the lane before; the writer had worked in the lead's session (round 1 of the exporter writer, 2026-12-30) | Set the implementer profile from who wrote this lane, and check it before the review starts |

## Design and scoring

| What happened | Do this |
|---|---|
| First scores of waves 1229 to 1237 were 79 to 89. Seven causes took most points: old file and line references, missed callers and test doubles, files missing in `Owned`, waiting for lanes that are not needed, one reviewer where safety needs two, cost claims without a measurement, guards without a negative control | Check these seven against the current `dev` before the first score (`ops/lead/tools/design_selfcheck.md`) |
| A score without reasons did not help the planner | The scorer gives per point: reason, evidence, fix, test that proves it, points regained, and the five most useful changes |
| The number of points still moved after two scores although only small points were open. A large plan then failed five checks in a row (60 to 76), each fix adding surface with new high findings; cut to one slice that runs in the test process, it passed at the third look (76, 90, 100). The next slice, cut small with its guards searched while planning, passed its lane in the first round (plan 68, 89, 100; code 92, 98), against four failed rounds for the account kit; the reviewer's exact wordings, put in verbatim, closed the second look's findings in one pass (2026-12-30) | After two failing plan rounds, make the plan smaller and score it again under the [current delivery gate](WORKING-INSTRUCTIONS.md#cognia-delivery-gate). After two failures with new high findings in what the fix added, cut to a slice that runs in the test process and approve slices one by one. Cut small from the start, search the guards in the plan and put a reviewer's exact wording in as given |
| A lane's first full suite failed two inventory tests: the reader opens an in-memory SQLite index, and the SQLite producer inventory was not among its owned files (2026-12-30) | When a lane adds something that a test inventories (SQLite producer, module, wheel content), own that test file and check the inventories while planning; the lane tools read the owned list from the lane's brief, not from the plan |
| Follow-up numbers were used twice (`FU-1` in two packages) | Put the wave in front of the number |
| "Byte for byte the same" in a brief made the writer keep a second copy of the old code (2026-12-28) | Ask for the same behaviour and name the comparison |
| An assembled plan built on a 96/100 plan scored 78 and 84: design safety properties had no lane, file or test, which the earlier score had not caught (2026-12-30) | Before a plan is scored, add a traceability table: requirement, design, lane, test, oracle |

## Tests and evidence

| What happened | Do this |
|---|---|
| A short trial of 4 questions (about 8 minutes, 2 threads) showed three faults that would have spoiled the planned run of 75 minutes (2026-12-27) | Before a long run try a few cases of each kind with a small model, and read the raw calls as well as the score |
| A scorer accepted "NOT FOUND" from a model whose every search had been refused | A negative answer passes only with proof that the search itself worked |
| A result log of an earlier run was read as the result of the new run (2026-12-23) | Write each result to a file that names the commit, and check the commit and the time before quoting a number |
| A changed function signature escaped review while tests of its callers were `NOT_RUN`. A lead run before review caught a defect in backlog 136 (2027-01-01) | Give the lead the blocked caller test nodes and require their results before closing a signature change. See [CASE A](WORKING-INSTRUCTIONS.md#case-a--software-automation-and-technical-systems) for who runs the tests and when. |
| A red run on an old commit used the new source by accident. Child Python processes in worktree tests also imported from the main checkout without a worktree `PYTHONPATH` | Export the complete old tree and set its own `--rootdir`. Set each child Python process's `PYTHONPATH` to the intended tree's `src` and verify the imported module's location when the revision matters. |
| A regression test failed for a reason unrelated to the bug | Read the traceback and confirm that the expected assertion or error caused the failure |
| Git Bash can resolve the real executable before its test double | Use `/DRIVE/...` paths in Bash PATH and check that the double resolves first |
| Printed cmd examples can break at placeholders | Quote placeholders and paste-test commands in cmd with synthetic values |
| Open stores interfere with test cleanup | Close stores in teardown and count cleanup errors separately |
| One full suite per merge took most of the waiting time | One suite for all lanes that are ready (merge train); tests run in parallel shards (`pt_shards.py`) |
| A lane passed its own tests and failed the import rule only in the full suite (wave 1237, REMOVE) | Name the layering test in the lane's test list when a lane adds an import |
| A review looked at the main checkout, not at the worktree with the change (2026-12-23) | Review and score briefs name the full path of the worktree and the commit |
| Two product lanes ran with one reviewer; the second reviewer, asked later, found a blocking error while the lane already waited for its merge (2026-12-23) | Two reviewers for product code from the start; ask both before the lane enters the merge train |
| One test failed once in a full suite with new packages. The cause was an old fault of the product: on Windows `Path.resolve()` misreports a file that another job creates or deletes at that moment (7,244 of 9,632 checks in a stress run) (2026-12-28) | Do not call a single failure flaky and do not blame the change; reproduce the suspected cause alone, then fix it |
| A long self-test broke because its script was edited while it ran (2026-12-28) | Run long tests on a frozen copy |
| The release runner passed review with a mocked start, then stopped at its first real start on four conditions of the PC, one after another (2026-12-28) | Give such a tool a start-only mode and run it on the real PC before the review |
| A writer replaced 80 tests by 20 and reported "20 passed" (2026-12-28) | Compare the test names with the base, not only the result |
| The published-archive checker failed on private permissions for its invented profile and on a fixture that put the anchor path in the wrong field (2026-12-30) | Run the checker against the real product with invented data before the day it is needed. Check fixtures against the product's response fields. |
| Install and upgrade evidence was tied to one commit, so late changes restarted the release checks (2026-12-30) | Reuse receipts when the install path is unchanged. Run the full suite on each candidate. |
| A startup rehearsal hit its deadline and passed on retry (2026-12-30) | Use the shared lock or limits independent of load. |
| In five Group II release startup rehearsals, the Python launcher could not find uv-registered Python 3.12 or 3.14. Both exited 3 on admission. All five exited 0 and removed their roots after the runner received explicit interpreter paths for those two selections (rerun log `g2-r6b/r6.log` in the lead package archive `_pkg/archive/maint-20270101.zip`) | Give the runner the explicit interpreter path when the launcher cannot resolve a selected version. |
| The release runner and the records expected the code `SCHEMA_NEWER` from an older program; the design never promised it as a response code (the answer is `PERMANENT_FAILURE`), and a released program cannot be changed (2026-12-30) | Take the expected answer from the design, not from the internal cause name, and judge a historical program only by refusal and preservation |

| A writer reported a departure from the design (`mode=rw` instead of `mode=ro`) as harmless; the static reviews did not judge it until the lead ordered a byte-identity test, which showed a real defect: the check merged the WAL into a newer ledger (2026-12-29) | Test every reported departure from the design by its effect, here file hashes before and after |
| That defect was wider than the finding: plain reads such as search and doctor merged the WAL too. Closing it at the shared open path took one more round than a fix per caller seemed to need | Look for the whole class at once and fix it at the shared path, with an inventory test for new openers |
| Access lists set in a measurement and a first test run of the kit left folders that their own user could not delete (2026-12-30) | No access-list experiment outside a test whose fixture undoes it; count the undeletable temp entries before and after |
| An administrator kit that changes the owner's PC could not prove its undo: it kept no record of what it made and guessed ownership from the present system (2026-12-30) | Build such a kit only on a design whose undo is trivially exact; prefer a boundary that the system provides and removes as a whole |
| A test helper that checks raw answers could be passed or bypassed by its own decoding: a decoder error left as another error type, and a repeated JSON member collapsed into the dict (review 89, 2026-12-30) | Validate the raw answer before it becomes a dict: reject repeated members in the decoder, turn decoder errors into the helper's own failure, and plant raw bad lines in its test |

## Tools and work flow

| What happened | Do this |
|---|---|
| Three files took three review rounds, publication commands took four asks, and a tool took three fix rounds around its first real use (2026-12-30) | Write acceptance criteria before work, run publication scripts in dry mode before review, and use one final privacy reader backed by an executable check. |
| A local model never made a valid call to our tools: every field was a `$ref`, and the chat template printed it with an empty type (2026-12-27) | Render the prompt that the model really gets (llama.cpp `/apply-template`) and check that names, types and allowed values are in it. A small schema is not yet a readable one |
| An MCP client showed a refusal without its reason, because the error result had no text | Put the error code and the safe message in `content`; do not rely on structured fields alone |
| A PowerShell runner set variables to `$null` through `[Environment]::SetEnvironmentVariable`; on current .NET they stayed as empty strings, and the program under test found no shell (2026-12-27) | Use `Remove-Item Env:NAME`, and print the child's environment once before the real run |
| A clean-up step stopped a process of another project, because Windows had reused the process id (2026-12-27) | Record the id together with the start time, and compare both before stopping |
| `ask_doc.sh` refused before dispatch when a writable output directory was inside a default read root | Put the output in a separate writable directory that does not overlap the read roots. |
| A retention keep glob of `.*` protected every entry because the matcher included the synthetic parent `.` | Exclude the synthetic parent while protecting real dot entries. The Python 3.15.3 regression suite went from 34 passed and 1 failed to 35 passed. |
| Stopping a waiting job left its queue lock and request behind | After every stop look at the locks and remove only your own |
| 250 scripts, each for one wave with fixed names and limits, drifted apart (removed 2026-12-21) | Extend the general tool or `lane.conf` |
| A hand-over document changed while lanes ran, and their checks stopped with "Stale base" | Documents go in one lead lane; recover a stopped lane with `lane_rejoin.sh` |
| Concurrent lane starts can exhaust a shared allowance | Use `cx_admit.sh` to space new cx starts by the configured interval and apply the configured pacing limit |
| `cx.standard` fixes often did not solve defects that were not trivial (2026-12-20) | `cx.effort` for core code and real fixes; `cx.standard` for tests and mechanical work |
| Concurrent jobs compete for shared resources | Use the [heavy-job window](WORKING-INSTRUCTIONS.md#cognia-delivery-gate) |
| A plan was scored, then its predecessors were merged; all its old points were closed and it still scored 75 (wave 1243, 2026-12-23) | After every merge refresh the plans that build on it, score again, and use `lane_ready.py` to check readiness under the [current delivery gate](WORKING-INSTRUCTIONS.md#cognia-delivery-gate) |
| Lanes and plans were started early, on commits that were still under test, to save time; the rework cost more than the wait | Strict order: merged, handed over in writing, next plan refreshed and scored, then start. Only independent work runs in parallel |
| A lane had to leave a merge train that was already running | Stop the train, remove the lane's request and the candidate, start the train again for the others |
| A long run for another project held the shared PC lock and cost the HE2A merge path 16 minutes (2026-12-30) | Ask for a booked slot and keep a ready waiter; record actual wait at the run boundary |
| After an update with npm 12 the tool did not start: npm skips install scripts now | `npm i -g PACKAGE --allow-scripts=PACKAGE`, then start the tool once before going on |
| Long command output can consume the review context | Limit every output; search for the marker line |
| Repeated reads of the same file were blocked by a guard | Wait once in the background for the terminal marker, then read the bounded result once |
| The lead's self-test ran one check after another: 7 minutes, over 20 on a busy PC; in nine parts, four at a time, 228 s with the same 337 checks (2026-12-28) | Split a slow check into independent parts, and prove that the list of checks is equal |
| `link_check.py` ignored an unknown option and walked the whole workspace for two minutes, closed folders included (2026-12-28) | A tool refuses unknown options; walks skip the folders of `closed_folders.txt` |

## Files, hand-over and privacy

| What happened | Do this |
|---|---|
| Plans, briefs and tools lived only in a folder on one PC; losing it would have stopped the work | `git_copy.py` copies what is needed to `ops/lead/`; refresh it in every lead docs lane and at session close |
| The hand-over brief contained a sentence about another project's private matter and was one step away from this public repository | `git_copy.py` stops on private data, and the lead reads the brief and the tracker before each commit. Matters of other projects stay out of both files |
| Names of other projects stood in files that are copied to the public repository | `private/git_copy.names` replaces them during the copy, and without it nothing is copied; search the copy for names before the commit |
| A record described Group II as remaining after it had finished | Check any record that says work is remaining against the latest results before starting that work. |
| Files were archived before their lessons were taken out | Digest first, then archive, then delete |
| A whole-workspace size and file count survey ran past 300 seconds and was stopped (2026-12-26) | Survey one folder at a time with a time limit |
| A base-guidance file reached its byte limit (2026-12-26) | Compress the text and keep the limit |
| Documents still pointed to archived files | Run `link_check.py` after every clean-up |
| A clean-up that deleted every empty folder also deleted the lock folders of two running lanes, and one lane stopped (2026-12-23) | Remove only folders that the clean-up itself emptied (`archive_plan.py` does this); an empty folder can be a lock |
| The handoff looked complete to its author, and every automatic check passed. A peer with only a fresh clone gave 65/100 (2026-12-27): start pages disagreed on the order of the next steps, and a merge needs review receipts that Git does not hold | Before a restart let an independent reader start from a fresh clone; automatic checks find missing files, not contradictions |
| Transcripts are removed after 30 days and temporary files after 7 | Results and decisions go to these documents on the same day |

## GPU

| What happened | Do this |
|---|---|
| A second model on the same GPU breaks the job that is already running | Look at free memory first, run one live job at a time, and start only when the GPU is free |
