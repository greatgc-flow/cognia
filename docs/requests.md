# Collected requests

Open requests of the owner and open steps. The owner ended the pause on 2026-12-27 at 14:03; the steps run in this order. State and background: [Handoff](HANDOFF.md). Remove an item when it is done and its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 3 | Full non-live suite and merge of `schema-inline`, alone on the PC, when the session with first call on the PC gives the lock. The short trial passed: 4 accepted `kb_search` ([STEP4, Runs](../ops/lead/plan/hermes-trial/STEP4.md#runs)) | [An unmerged lane](../ops/lead/README.md#an-unmerged-lane). First full suite on the lock file `caf8c4b` too: if it fails, compare with the lock file of `8b74d90` | `MERGED_PUSHED`. Then: two low review follow-ups ([plan](../ops/lead/plan/schema-inline/PLAN.md)) to the backlog, item 89 closed, listing size in Measurements |
| 4 | Whole step 4 of the Hermes trial, alone on the PC, when that session offers the time, at the latest Monday 2026-12-28 after 10:00; it may run in parts | STEP4, Commands, after the last commit (the run pins it) | 20 + 5 + 5 cases scored |
| 4a | Lane for [backlog item 90](BACKLOG.md): a type for every served field | After the merge of step 3 (same function): lane from the [approved plan](../ops/lead/plan/schema-type/PLAN.md) (100/100), suite, two reviews. It does not hold up step 4: the `qwen4` template shows the whole schema | Merged, item 90 closed |
| 5 | Step 5: checks, result table, report to the owner | [Trial plan](../ops/lead/plan/hermes-trial/PLAN.md) | H1 to H6 answered |
| 6 | PeerHub 0.47.22 or later | Only when `peerhub update --plan` shows no block (shared store). A read-only ag ask then first needs one pass of `peerhub probe --live --only ag.read_only_tools` per config home; for a shared home ask the other sessions first | Version noted in Handoff |

Steps 1 (times agreed with the other sessions) and 2 (short trial) are done. One line goes to the other sessions at start and end of each heavy run.

## Waiting for the owner

| Question | Recommendation |
|---|---|
| Which scope has a first release? Install, upgrade and external-drive checks are NOT_RUN | Decide after step 5 |
| May Hermes be linked to the real knowledge base, and which entries may it read? Closed until a new decision | Decide after the report of step 5 |
| Which distribution name, if it is ever published on PyPI? `cognia` is taken by another project | Only when publishing is planned |

## Standing requests of the owner

- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
