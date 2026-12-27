# Collected requests

Open requests of the owner and open steps. The owner ended the pause on 2026-12-27 at 14:03; the steps run in this order. State and background: [Handoff](HANDOFF.md). Remove an item when it is done and its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 5a | Repeat of the Hermes trial for H2 with a stop rule, approved by the owner on 2026-12-27: 11 cases, alone on the PC | [STEP4, Repeat](../ops/lead/plan/hermes-trial/STEP4.md#repeat-for-h2-with-a-stop-rule) | H2 answered again, H1 not worse; then ask the owner which entries Hermes may read |
| 6 | PeerHub 0.47.22 or later | Only when `peerhub update --plan` shows no block (shared store). A read-only ag ask then first needs one pass of `peerhub probe --live --only ag.read_only_tools` per config home; for a shared home ask the other sessions first | Version noted in Handoff |

Steps 1 to 5 are done (times agreed, short trial, `schema-inline`, `schema-type`, Hermes trial steps 4 and 5). One line goes to the other sessions at start and end of each heavy run.

## Waiting for the owner

Nothing at present: the owner decided the open questions on 2026-12-27 ([Decisions](DECISIONS.md#after-the-hermes-trial-owner-decision-2026-12-27)). After a pass of step 5a the owner names the entries Hermes may read. Before a first release the install, upgrade and external-drive checks (NOT_RUN) come first; then its scope is fixed.

## Standing requests of the owner

- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
