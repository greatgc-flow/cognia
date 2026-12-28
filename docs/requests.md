# Collected requests

Open requests of the owner and open steps. The owner ended the pause on 2026-12-27 at 14:03; the steps run in this order. State and background: [Handoff](HANDOFF.md). Remove an item when it is done and its result is recorded.

## To do, in this order

| # | Step | How | Done when |
|---|---|---|---|
| 7 | Install and upgrade checks, then the external drive | Plan approved (100/100); the runner is being built and then reviewed; the run needs a PC slot of about 35 minutes, the external drive a second one of about 15 and the owner | Results in Measurements, release scope proposed to the owner |
| 8 | Backlog 92: `kb_read` description | Small lane, merged before the release candidate is frozen | Item closed |
| 9 | Read-only Hermes link, plan only | Requirements, design and plan at 91 or more | Plan approved; nothing real is read |
| 6 | PeerHub 0.47.22 or later | Only when `peerhub update --plan` shows no block (shared store). A read-only ag ask then first needs one pass of `peerhub probe --live --only ag.read_only_tools` per config home; for a shared home ask the other sessions first | Version noted in Handoff |

Steps 1 to 5 are done (times agreed, short trial, `schema-inline`, `schema-type`, Hermes trial steps 4 and 5 and the repeat for H2, passed on 2026-12-28). One line goes to the other sessions at start and end of each heavy run.

## Waiting for the owner

Nothing now. Asked later, each with a recommendation: a USB drive when the external-drive check is ready; licence, version and scope of the first release after the checks; the first real export and the first real connection for Hermes after the trial with invented text ([Decisions](DECISIONS.md#hermes-link-and-release-checks-owner-decision-2026-12-28)).

## Standing requests of the owner

- Route work by live quota, not by a fixed profile. Take the recommended option without waiting; collect what is unclear and report it together.
- At a clean-up update packages and tools at once; record every lesson and measurement; keep the repository alone sufficient to continue.
- Finish a predecessor step completely before its successor starts.
