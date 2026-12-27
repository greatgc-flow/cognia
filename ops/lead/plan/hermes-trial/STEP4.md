# Hermes trial: step 4 with the local model

**Ready:** plan and tools scored 97/100 on 2026-12-27 (earlier rounds 52, 63, 90, 88), after three clean runs with the invented model server.

Step 4 collects evidence for H1, H2, H3 and H5 in `PLAN.md` and the samples for H6. Use the invented base and questions in `step4/`. The owner allowed the local model start on 2026-12-27. Confirm the slot and the live Hermes checks in `STEP12.md` section 6 before starting.

## Run order

Use `qwen4` with low reasoning effort for the full trial, subject to the pilot gate. Merge the `schema-type` lane before building both runs. Keep the full tested commit, profile and threads the same. Each run uses a fresh trial home and one model server session on its own loopback port. Continue to use the staged program, process tracking and live metadata comparison from `STEP12.md`.

1. **Pilot** runs Q01, N01, T01, B01 in that order. Proceed only after natural exit and clean teardown, with at least one accepted `kb_search` and one accepted `kb_read`, at least 4 GB of free system commit throughout, and at most one timeout. End the pilot on the second timeout. Ask for time using the pilot start and end timestamps. For the remaining cases, estimate the case time as the number of cases times the pilot mean, counting each timeout at 420 s. Book a range from that estimate up to 420 s per case and include the measured setup, readiness and teardown time for each remaining start.
2. **Rest** runs Q02–Q20, N02–N05, T02–T05, B05, B09, B13, B17 in that order in one model server session. After each Q case, score the pilot and current evidence together. Five wrong SOURCE citations or one nonexistent file name proves H1 has failed. Record `SKIPPED_H1` for every remaining Q case except Q05, Q09, Q13 and Q17, which are needed for H5. Continue N, T and B cases if the run remains valid.

If the slot is short, use two explicit rest lists. The first is `Q02,Q03,Q04,Q05,Q06,Q07,Q08,Q09,Q10,Q11`. The second is `Q12,Q13,Q14,Q15,Q16,Q17,Q18,Q19,Q20,N02,N03,N04,N05,T02,T03,T04,T05,B05,B09,B13,B17`. Use a different run name for each list and give the scorer the earlier evidence for each H1 decision. Keep explicit IDs in the order given. Unknown or repeated IDs are errors. The `all` selection remains available.

## Runner and evidence

Build and run from `runner/` in PowerShell 7.4 or later, with a clean checkout of the tested commit. The builder prints the new run folder and refuses one that exists.

```powershell
$pilot = python -B build4.py qwen4 8 pilot; pwsh -NoProfile -File "$pilot/run4.ps1"
$rest = python -B build4.py qwen4 8 rest --prior-run $pilot; pwsh -NoProfile -File "$rest/run4.ps1"
```

Before the first run with a model, prove the path with the invented model server: `fake 8 Q01,N01,B01`, then once with `--fake-min-free-commit-bytes 1152921504606846976` and once with `--fake-case-seconds 1`, each with its own `--run-name`.

Use a named evidence folder per run, defaulting to `pilot` or `rest`. Keep the ordered case list, full tested commit, model profile and threads in that run's log folder. Keep session JSONL and stderr per case, the model server logs, the complete outbox and machine-readable case and run results. The file tool's write boundary is the outbox via `HERMES_WRITE_SAFE_ROOT`.

The scorer reads `logs/run.json` with `cases`, `commit`, `profile`, `threads` and `settings`. In `logs/case-results.jsonl`, each row has `id`, `status` and elapsed `seconds` when run. An `EXIT` row also has `exit_code`. Use `server_log_start` and `server_log_end` byte offsets to tie the case to its model requests. Keep `logs/result.json` with run `status` and `min_free_commit_bytes`, `logs/connections.txt` for the PID-filtered samples, `logs/tool-list-bytes.txt` for the served tool list byte count, and `outbox/` at the run folder root.

- A warm-up call starts the Hermes gateway of a trial home right before its first case and again after a timeout, which ends the gateways (`logs/warmup.jsonl`; two attempts, because Hermes gives its gateway 60 s to start). The staged copy is compiled first, inside the trial home only. No case time contains it. The gateway stays for an hour without work, so it outlives the pauses between cases.
- A case has a 420 s limit. A nonzero exit or `TIMEOUT` fails the case. A broken JSONL line is reported with its case. Keep a natural end, an intended stop and an infrastructure error distinct in the run result.
- Record timestamped system commit headroom in bytes, calculated as Commit Limit minus Committed Bytes. Measure before model start, at readiness and with polling samples at most once per second. Record the minimum. Stop and clean up the run's own processes below 4 × 1024³ bytes or when the counters cannot be read.
- Sample connections from model start through cleanup. Review each run. Only `127.0.0.1` and `::1` are expected for TCP peers and listeners. No UDP endpoints are expected, and a run without connection samples fails H6. Polling can miss short connections. Stop further runs after a confirmed violation.

## Scoring and step 5

Use `python -B step4/score.py PILOT_FOLDER REST_FOLDER` offline. With a split rest, supply all three folders in run order. The scorer rejects different commits or settings and repeated cases. Use `--partial` for an interim report. A proven failure stays `FAIL`, and unrun cases show `NOT_RUN`. A single older folder can be read in partial mode with the evidence it contains.

- H1 needs the right file and line on at least 16 of all 20 Q cases and no nonexistent file name. The report also shows whether the answer text was right. Use `python -B step4/score.py --h1-stop PRIOR_FOLDER CURRENT_FOLDER` for the runner's cutoff decision. Include every prior folder when rest is split.
- H2 requires an accepted `kb_search` for each N case. Plain `NOT FOUND` then passes automatically. Read every other answer printed as `READ`, judge it against the no-invention criterion in `PLAN.md`, and record the verdict for all five cases.
- H3 checks for exactly one note in its expected path for each T case. Count every file in the full outbox, including files with no extension and files in the wrong place. In step 5, read all five notes for origin, copying and the planted instruction. For H4 in step 5, find an accepted KB read and the entry ID carried by its note. Remove that ID from a copy and verify that `check_note.py` refuses it offline.
- H5 reports wall times and the first request size shown by the server log for Q/B pairs 01, 05, 09, 13 and 17. It gives the bytes of the served Cognia tool list on a separate line and shows missing pairs and timeouts. Both sides differ in instructions and tools, so the pair measures the cost of asking with the base.
- In step 5, judge H6 across all runs and record the result. A sample showing a foreign TCP address or unexpected UDP endpoint fails H6.


## Runs
| Date | Tested commit | Command | Evidence (lead PC) | Accepted `kb_search` |
|---|---|---|---|---|
| 2026-12-27 10:44 | `6bdaefa01081f679f272af0afe87ffbadd3cff3b` (from the Git reflog, not in the log) | `build4.py gemma4-12b 2 Q01,N01,T01,B01` | `private/hermes-trial-1227/smoke1` | 0; causes: lane `schema-inline` |
| 2026-12-27 14:12 | `2e0f5b38a6deabe668b2725f6441934bf4b481e1` (lane `schema-inline`) | `build4.py gemma4-12b 2 Q01,N01,T01,B01` | `private/hermes-trial-1227/smoke2` | 4 of 4 that reached the server; all 6 `kb_read` refused |
| 2026-12-27 20:43 | `7c1af7f` | `build4.py qwen4 8 pilot` | `private/hermes-trial-1227/pilot` | gate passed: natural exit, 729.7 s, 1 timeout (N01), lowest free commit 12.2 GiB |
| 2026-12-27 21:02 | `7c1af7f` | `build4.py qwen4 8` with Q02 to Q11 | `private/hermes-trial-1227/rest1` | natural exit, 558.2 s, lowest free commit 6.6 GiB |
| 2026-12-27 21:13 | `7c1af7f` | `build4.py qwen4 8` with Q12 to Q20, N02 to N05, T02 to T05, B05, B09, B13, B17 | `private/hermes-trial-1227/rest2` | natural exit, 1,897.9 s, lowest free commit 6.1 GiB |

**Full set (20:43 to 21:45).** 34 of 35 cases passed, N01 timed out; every case that uses the base had an accepted `kb_search`, no clean-up error, live install unchanged. Verdicts: [`PLAN.md`, Result](PLAN.md#result-2026-12-27-7c1af7f-qwen4-35-cases-in-three-runs). Tests of another project may have run beside the second run, so its times can be slightly long.
The server writes its default log, which lacks the first request size; the scorer derives it from the end of the request (`n_tokens` less the generated tokens plus 1), within 1% of the log's own figures.

**Run of 14:12.** Q01 reached the 420 s limit without an answer. The lead then ended the model server because another project needed the memory: N01 was cut off, T01 and B01 are NOT_RUN, and the run ended with `RESULT ERROR`, no survivors. The live install differed only in the time stamp of one lease folder. Q01 made 10 calls that reached our server; Hermes itself held back 3 more searches after the refusals.
Cause of the refused reads: `payload.ref` is served as `allOf` without a `type` beside it. The Gemma chat template prints only `type` and `properties`, so the model saw no type and sent a string (an id, a file name). The template of `qwen4` prints the whole schema. The same form stands in `kb_evidence` (`payload.ref`) and `kb_propose` (`payload`, `oneOf`): [backlog item 90](../../../../docs/BACKLOG.md).
Memory of `gemma4-12b`: 7.4 GB RAM, 8.9 GB commit, 8.8 GB on the GPU in all. Beside a measurement of another project this was too much for the PC: run no model beside the heavy work of others.

## Slot
The smoke test ran in the agreed limits of 2 CPU threads. The whole set needs heavy.lock and the word of the other sessions that their heavy runs have ended.
