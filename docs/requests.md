# Collected requests

Open requests of the owner and open steps, collected during the pause of 2026-12-27, to be done in one go. **Start nothing here before the owner says to go on.** State and background: [Handoff](HANDOFF.md). Remove an item when it is done and its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 1 | Agree on a time with the other sessions that share the PC | Short trial 8 min, full suite 13 min, long run 75 min. One line to them at start and end of each heavy run | They agreed |
| 2 | Second short trial, on the code of lane `schema-inline` (`2e0f5b3`) | [STEP4, Commands](../ops/lead/plan/hermes-trial/STEP4.md#commands). Only on the lead PC: needs the local model and the Hermes install | At least one accepted `kb_search`, recorded in STEP4 |
| 3 | Full non-live suite and merge of `schema-inline` | [An unmerged lane](../ops/lead/README.md#an-unmerged-lane). First full suite on the lock file `caf8c4b` too: if it fails, compare with the lock file of `8b74d90` | `MERGED_PUSHED`. Then: two low review follow-ups ([plan](../ops/lead/plan/schema-inline/PLAN.md)) to the backlog, item 89 closed, listing size in Measurements |
| 4 | Whole step 4 of the Hermes trial | STEP4, Commands, after the last commit (the run pins it) | 20 + 5 + 5 cases scored |
| 5 | Step 5: checks, result table, report to the owner | [Trial plan](../ops/lead/plan/hermes-trial/PLAN.md) | H1 to H6 answered |
| 6 | PeerHub 0.47.22 or later | Only when `peerhub update --plan` shows no block (shared store). A read-only ag ask then first needs one pass of `peerhub probe --live --only ag.read_only_tools` per config home; for a shared home ask the other sessions first | Version noted in Handoff |

If step 2 again gets no accepted call, do not merge: find the cause in the server log first.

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
