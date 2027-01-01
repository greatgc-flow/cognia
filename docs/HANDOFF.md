# Cognia handoff

## State

- **Latest, 2027-01-01.** Product checkpoint `d725261`. Check the current `dev` tip with `git log -1 dev`. `main` is still v0.1.0. Full suite on `d725261`: 5,063 passed, 5 skipped, 28 deselected.
  - **Group II tool fixes: complete.** Public-text scan merged, release runbook dry runs and start rehearsals complete ([runbook test results](MEASUREMENTS.md#group-ii-release-runbook)), receipt reuse dropped by the owner.
  - **Backlog 133, 134, 136, 137: closed.** 133 by the owner without a change ([decision](DECISIONS.md#backlog-133-closed-without-a-change-2027-01-01)). A dependency merge now syncs the environment back to the main checkout. The unused `confirm_restore` is gone. `EXPORT_BUSY` and `INVALID_SYNTAX` say what to do next. The lane was approved with 96.
  - **[Backlog 135](BACKLOG.md#backlog-135): prepared.** Waiting for the next occurrence.
  - **Maintenance.** Completed clean-up is recorded in an archive outside this repository (`_pkg/archive/maint-20270101.zip` on the lead PC; ask the owner if its evidence is needed). Onboarding trimmed. The merge of 11 package updates (`uv.lock` only, two approvals, branch `deps/deps-0101` on GitHub, tip `854609c`) is not run yet, see Next steps. In a clone, check `dev`’s `uv.lock` for `numpy` 2.6.0. If it is absent, fetch that branch, have it reviewed once more (the receipts stay on the lead PC), run the full suite, merge, and delete the branch.

- **Release, 2026-12-30.** Cognia v0.1.0 is a GitHub pre-release from `859dbf3`. See [release checks](MEASUREMENTS.md#24-whole-user-path-on-windows-cmd-one-run) and [owner decisions](DECISIONS.md#first-release-closing-decisions).
- **Hermes exporter and invented trial complete.** HE7R merged at `f821648`. HE8 ran through the real reader on invented entries. See the [checkout command and approval gate](DECISIONS.md#checkout-only-first-publication) and [trial results and limits](MEASUREMENTS.md#invented-replacement-withdrawal-and-restore-trial-2026-12-31).
- Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md). See [Measurements](MEASUREMENTS.md) for past runs and coverage gaps.

## How to continue

Follow [Restore and continue](../ops/lead/README.md#restore-and-continue) on a fresh clone. Start the first ready item below. Before starting a new chain, follow the [tracker’s start rule](../ops/lead/plan/TRACKER.md#next-work-and-waiting-items) and the [delivery gate](WORKING-INSTRUCTIONS.md#cognia-delivery-gate).

## Decisions

Only the owner can lift a pause. A pause also covers suites and trials.

Use the [decision register](DECISIONS.md) for authority and approvals. The [hard rules](../AGENTS.md#hard-rules) govern every task. External canon authority is read and propose. Keep sealed answers, real knowledge-base content and private files closed. Use invented data.

## Open issues

- [Backlog](BACKLOG.md) tracks product and lead-tool follow-ups, including the browser walkthrough. [Measurements](MEASUREMENTS.md#8-not-measured-yet) records unmeasured items.
- [Lead tool versions and clone proofs](MEASUREMENTS.md#43-lead-tool-checks-2026-12-25-after-fix-round-1d-windows-git-bash). The clone proof and the rest of the step 11 scope remain open in [Requests](requests.md#scope-of-step-11-clean-up-and-self-improvement). The ag probe is conditional ([step 10](requests.md#rest-of-step-10-tool-update)).

## Next steps

Steps 1 and 2 are ready; the later main steps wait for an outside input. In this order:

| # | Step | Waits for |
|---|---|---|
| 1 | Merge the package updates: on the lead PC `bash tools/merge_deps.sh deps/deps-0101 854609c` from `_pkg` (full suite, push, environment sync). In a clone: see State | A free PC: at least 9 GB RAM and no long run of another project |
| 2 | Less repeated work: one tool that tests, installs, mirrors, checks and commits staged documents; generated head commit in the resume line; old rules checked for their purpose; then a dated plan of all open items (owner request, 2027-01-01; [brief](../ops/lead/briefs/speed-plan.md)) | Nothing. May run beside step 1, but commits on `dev` only after it |
| 3 | Reviewer seats: keep ag out, or bring it back | The owner. Recommended: keep it out. Its plan changed on 2027-01-01 and `ag.deepthink` was reported as no longer offered. The local and shared defaults leave ag out. See [lane.conf](../ops/lead/tools/lane.conf) for how to opt in after approval |
| 4 | Launcher for the Hermes link, then the live run (step 9) | Hermes facts; R7 gates the live run |
| 5 | Rest of the tool update (step 10), then the pace rule (step 13) | [R1](requests.md#collected-for-the-next-start) stays on hold pending the maintainer score and repeat copy check. Step 13 also needs the owner-supplied package in [Requests](requests.md#to-do-in-this-order) |
| 6 | Step 11 clone proof and [remaining clean-up](requests.md#scope-of-step-11-clean-up-and-self-improvement) | A quiet PC for the clone proof |
| 7 | [Backlog 130](BACKLOG.md) and [135](BACKLOG.md#backlog-135) | A next occurrence. The cause of 130 is not proven; read the captured thread stacks and the job state before any fix |

Details and the done criteria: [ordered requests](requests.md#to-do-in-this-order).

**Working notes from 2027-01-01**

- The owner asked to spare cc as far as possible. Give work to cx.
- Another project was running long tests on the lead PC. Check the current shared-PC state using the [pre-suite check](../ops/lead/plan/TRACKER.md#next-work-and-waiting-items) before starting a full suite.
