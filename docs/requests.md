# Collected requests

Open requests of the owner and open steps. The owner ended the pause on 2026-12-27 at 14:03; the steps run in this order. State and background: [Handoff](HANDOFF.md). Remove an item when it is done and its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 5a | Repeat of the Hermes trial for H2 with a stop rule in the instruction: five new questions without an answer, five answerable ones as a control. Needs the PC alone | [Trial plan, Result](../ops/lead/plan/hermes-trial/PLAN.md#result-2026-12-27-7c1af7f-qwen4-35-cases-in-three-runs); proposed to the owner 2026-12-27 | H2 answered again, H1 not worse |
| 6 | PeerHub 0.47.22 or later | Only when `peerhub update --plan` shows no block (shared store). A read-only ag ask then first needs one pass of `peerhub probe --live --only ag.read_only_tools` per config home; for a shared home ask the other sessions first | Version noted in Handoff |

Steps 1 to 5 are done (times agreed, short trial, `schema-inline`, `schema-type`, Hermes trial steps 4 and 5). One line goes to the other sessions at start and end of each heavy run.

## Waiting for the owner

| Question | Recommendation |
|---|---|
| Which scope has a first release? Install, upgrade and external-drive checks are NOT_RUN | Leave Hermes out of the first release; run the three checks first, then fix the scope |
| May Hermes be linked to the real knowledge base, and which entries may it read? Closed until a new decision | Not yet: first step 5a. Then read-only, and only entries the owner has approved for this recipient |
| Which distribution name, if it is ever published on PyPI? `cognia` is taken by another project | Only when publishing is planned |

## Standing requests of the owner

- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
