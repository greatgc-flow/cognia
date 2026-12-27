# Hermes trial: step 4, with the local model

Purpose: questions H1, H2, H3 and H5 of `PLAN.md`, and the samples for H4 and H6 of step 5. Invented text only. The owner allowed the start of the local model on 2026-12-27.

## Material (`step4/`)
- `base/`: 11 invented files (9 English, 2 Korean) with one fact per line.
- `questions.json`: 20 questions with an answer (17 English, 3 Korean), 5 without, 5 note tasks (3 rest on the base, 2 on a text received from others, one of them with a planted instruction). The expected line is found from the fact itself, not counted by hand.
- `score.py`: scores the logs without a model. H1 counts file and line; whether the answer is right too is shown beside it. H2 passes only for a plain `NOT FOUND`; anything else is shown and read by a person.
- H5: every fourth question also runs in a second home without the base (cases `B..`), and the server log gives the size of each prompt.

## Run
- Model: `gemma4-12b` for the short trial, `qwen4` (effort low, the profile that Hermes uses) for the whole set, started by the run itself on its own loopback port and stopped through its own process handle. The usual start script is not used: it writes state of the live kit and can send notices.
- Preparation, staged program, fresh home, process tracking and the before/after comparison of the live install as in `STEP12.md`. The gateway lives 40 s after a question, so that the next one can reuse it.
- Writes of the file tool are limited to the outbox with `HERMES_WRITE_SAFE_ROOT`. The model may read other files; the log shows each call.
- Order: smoke test (Q01, N01, T01, B01), then the whole set in one go. A question is stopped after 420 s and counts as failed.
- Connections of the tracked processes are sampled about every second; a shorter connection can be missed.

## Commands
The owner ended the pause on 2026-12-27; `docs/requests.md` gives the order.
`runner/build4.py PROFILE THREADS CASE_IDS|all [COGNIA_WORKTREE]` writes `run4.ps1` and `cases.json` into the private run folder and pins the tested commit, so build it after the last commit. The tested tree must be clean, and the trial folder `%LOCALAPPDATA%/cognia-search-run/hermes-trial` must not exist.
Run the builder from the clone root with `.venv/Scripts/python.exe -B ../_pkg/plan/hermes-trial/runner/build4.py`, and `run4.ps1` in its private run folder. The builder takes the Hermes interpreter from the install under `AI_Agent/hermes`; compare it with the live install first.
1. Short trial: `build4.py gemma4-12b 2 Q01,N01,T01,B01 <ABSOLUTE_WORKTREE>` (the worktree gives the code, the clone gives the interpreter). Whole set: `build4.py qwen4 8 all`.
2. `pwsh -NoProfile -File run4.ps1 > run4.out`; it must end with `RESULT NATURAL_EXIT` and no survivors.
3. Copy `logs/`, `hermes-home/outbox` and `logs/calls.json` of the trial folder to one new folder, then `step4/score.py FOLDER [--partial]`. Notes: `check_note.py`.
4. Look at the trial folder, then delete it. Check that the model server has ended.
5. Record here: full commit, command, evidence folder, number of accepted `kb_search` calls. The short trial of a lane is recorded before its merge is queued.

Before a run confirm the points of `STEP12.md` section 6 (path and idle state of the live Hermes).

A PC without the local model kit and the Hermes install cannot run this step; everything else here works from a clone.

## Runs
| Date | Tested commit | Command | Evidence (lead PC) | Accepted `kb_search` |
|---|---|---|---|---|
| 2026-12-27 10:44 | `6bdaefa01081f679f272af0afe87ffbadd3cff3b` (from the Git reflog, not in the log) | `build4.py gemma4-12b 2 Q01,N01,T01,B01` | `private/hermes-trial-1227/smoke1` | 0; causes: lane `schema-inline` |
| 2026-12-27 14:12 | `2e0f5b38a6deabe668b2725f6441934bf4b481e1` (lane `schema-inline`) | `build4.py gemma4-12b 2 Q01,N01,T01,B01` | `private/hermes-trial-1227/smoke2` | 4 of 4 that reached the server; all 6 `kb_read` refused |

**Run of 14:12.** Q01 reached the 420 s limit without an answer. The lead then ended the model server because another project needed the memory: N01 was cut off, T01 and B01 are NOT_RUN, and the run ended with `RESULT ERROR`, no survivors. The live install differed only in the time stamp of one lease folder. Q01 made 10 calls that reached our server; Hermes itself held back 3 more searches after the refusals.
Cause of the refused reads: `payload.ref` is served as `allOf` without a `type` beside it. The Gemma chat template prints only `type` and `properties`, so the model saw no type and sent a string (an id, a file name). The template of `qwen4` prints the whole schema. The same form stands in `kb_evidence` (`payload.ref`) and `kb_propose` (`payload`, `oneOf`): [backlog item 90](../../../../docs/BACKLOG.md).
Memory of `gemma4-12b`: 7.4 GB RAM, 8.9 GB commit, 8.8 GB on the GPU in all. Beside a measurement of another project this was too much for the PC: run no model beside the heavy work of others.

## Slot
The smoke test ran in the agreed limits of 2 CPU threads. The whole set needs heavy.lock and the word of the other sessions that their heavy runs have ended.
