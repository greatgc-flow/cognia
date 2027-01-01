# Cognia handoff

## State

- **Latest, 2027-01-01.** Last product change on `dev`: `d725261`. No lane, job or unpushed work is open; every local branch is merged. `main` is still v0.1.0. Full suite on `d725261`: 5,063 passed, 5 skipped, 28 deselected.
  - **Group II tool fixes: complete.** Public-text scan merged, release runbook with dry runs and start rehearsals done (its 187 tests passed again), receipt reuse dropped by the owner.
  - **Backlog 134, 136, 137: closed.** A dependency merge now syncs the environment back to the main checkout. The unused `confirm_restore` is gone. `EXPORT_BUSY` and `INVALID_SYNTAX` say what to do next. The lane was approved with 96.
  - **Backlog 135: prepared.** A failing help sample now names itself and its time.
- **Release, 2026-12-30.** [Cognia v0.1.0](https://github.com/greatgc-flow/cognia/releases/tag/v0.1.0) is a GitHub pre-release from `859dbf3`. Candidate startup, install and upgrade checks and the published source archive check passed. The reduced cloud-synced drive check was omitted after its tool failed to verify cleanup. [Release checks](MEASUREMENTS.md#24-whole-user-path-on-windows-cmd-one-run) · [Closing decisions](DECISIONS.md#first-release-closing-decisions).
- **Exporter, 2026-12-31, complete at `f821648`.** HE7R is complete: a newer export replaces a published one, withdrawal and retirement work, and a restored or cut record is repaired ([decision](DECISIONS.md#replacing-and-withdrawing-a-published-export-lead-decision-2026-12-31)). Reader slices A–C and HE1–HE2B were already merged (HE2B `bd1c4ad`). HE4 name audit (`10875a3`), HE5 citation audit (`ca07a62`) and HE3 decisions store (`1adc208`) merged on 2026-12-30. HE6A repeats the audits and withholding until stable; HE6B binds the audit report and handoff; HE7 runs all 11 fault controls for a first publication. The three landed together on 2026-12-31. Both reviewers approved the assembled tip in the lane, completing X1. [Suite receipt](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints).
- From a source checkout use `python -m cognia.cli.hermes_link_export`. The installed wheel excludes the Hermes link modules, and the shipped `cognia` CLI has no exporter entry. A newer export replaces the published folder, and a run sets aside a folder that may serve a withdrawn entry, even when it refuses. `--withdraw` takes an entry out of service and records it, and `--repair` brings the store, marker and journal together again. [Decision](DECISIONS.md#checkout-only-first-publication).
- The exporter has used invented entries only. A real export requires its own design and direct owner approval. `pyright` was run on the HE7R files; its findings are no gate and were not all read. **NOT_RUN:** live tests, Linux, power loss and a real full disk.
- Search-speed package: merged as `e44bb06` on 2026-12-26 ([Gate 1 record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952); suite counts: [Measurements, section 4.2](MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints)). `pyright` (not installed) and live tests are NOT_RUN.
- Waves 1241, 1243, 1244 complete (M04 diagnostic remains; user path: `docs/MEASUREMENTS.md` 2.4).
- Meaning-search practice measurement and one sealed run are done; sealed results stay private, figures unpublished (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open. `schema-type` ([plan](../ops/lead/plan/schema-type/PLAN.md)) is merged (`e28c1b6`), after `schema-inline` (`f0233fd`). Earlier lanes and scores are in the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md).
- Lead tools: earlier re-review 97 and 94 (2026-12-25). NOT_RUN: the real suite-stop path. [Backlog](BACKLOG.md#f-lead-tools-re-review-of-2026-12-25). Since 2026-12-30 every peer ask starts with a shared base text (`823898f`). The owner accepted that change of the lead PC's working rules after a gate of checks; gaps: no probes from before it (a file comparison stands in), and older sessions keep the old rules until restarted. Three guard fixes: `3b4e82c` (cx 88, then 95).

## How to continue

1. Clone with `git clone -b dev https://github.com/greatgc-flow/cognia` and compare Git history to this state. The lead may push, merge to `main` and release once the checks have passed (owner, 2026-12-26).
2. Follow `ops/lead/README.md` to install/restore lead files. In a clone, the files of `_pkg/` are under `ops/lead/`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue with the first open step under Next steps; the collected list is [requests](requests.md). Approvals stay valid on the same commit; a merge on a PC without the review receipts needs a new round ([why](../ops/lead/README.md#an-unmerged-lane)). New work requires written handover, refreshed plan, score >=81 and Ready line. Before a full suite, follow the tracker's pre-suite check.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- Why the lead tools and checks work as they do: [lead decision of 2026-12-28](DECISIONS.md#lead-tools-and-checks-lead-decision-2026-12-28).
- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- The KURE-v3 trial is deferred, `e5-small` stays for meaning search, and the item is closed. [Lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26)
- Lane ordering, 81-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.

- Release rule (owner, 2026-12-26): passed checks suffice for push, merge to `main` and release here. Any other transfer outside the lead PC, real data, hooks and settings still need the owner.
- Without an answer from the owner the lead takes the recommended option and goes on, except where this file or `AGENTS.md` requires the owner's yes. A pause ends only with the owner's word.
- A merge takes only the approved candidate. The review and evidence rules are in [Working Instructions](WORKING-INSTRUCTIONS.md#efficient-delivery).

## Open issues

- Common-word search: measured on `e44bb06`; larger corpora and several checks on merged `dev` are NOT_RUN ([Measurements, section 2.1](MEASUREMENTS.md#21-scale-by-file-count-kb_scalepy-synthetic-60-linesfile)).
- Browser walkthrough pending; follow-ups: `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- The local Gemma and Hermes trials are done ([Measurements, section 3](MEASUREMENTS.md#3-models-and-gpu)).
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.
- HE8 is complete, on an invented repository in the knowledge-base layout; all results were reported by the knowledge-base side. First publication passed at `f533b07` ([figures](MEASUREMENTS.md#invented-first-publication-trial-2026-12-31)). Replacement, withdrawal, retirement and restore ran at `62c7953` with the real reader: 26 of 27 cases passed ([figures](MEASUREMENTS.md#invented-replacement-withdrawal-and-restore-trial-2026-12-31)). The other one is a known limit: if the served folder, store, marker and journal are all put back together, a withdrawn entry is published again.
- The full suite waits for the suite hold and the shared test lock on the lead PC (`_pkg/tools/suite_gap.sh` can open a gap).
- Guard hook on the lead PC: what it counts and its last score are in [requests](requests.md#waiting-for-the-owner) Q4; [env check](../ops/lead/tools/ENV-CHECK.md).
- Not checked: whether the subagent default (Sonnet, set 2026-12-26 with the owner's yes) takes effect.
- Lead PC tool versions and clone proofs: [Measurements, section 4.3](MEASUREMENTS.md#43-lead-tool-checks-2026-12-25-after-fix-round-1d-windows-git-bash). Open: the ag probe ([requests](requests.md#rest-of-step-10-tool-update)) and a clone-proof repeat (step 11).

## Next steps

No main step can start without an outside input. In this order:

| # | Step | Waits for |
|---|---|---|
| 1 | [Backlog 133](BACKLOG.md): close it, or keep it open | The owner. Recommended: close without a change. A tried fix added about 50 lines to the privacy scan and loosened it, for a rare refusal that lets nothing through; it was left out of the lane |
| 2 | Reviewer seats: keep ag out, or bring it back | The owner. Recommended: keep it out. Its plan changed on 2027-01-01 and `ag.deepthink` was reported as no longer offered. The lead PC's local routing names no ag seat; the shared defaults in `ops/lead/tools/lane.conf` still do, so set local seats on another PC before the first review |
| 3 | Launcher for the Hermes link, then the live run (step 9) | Hermes facts; R7 gates the live run |
| 4 | Rest of the tool update (step 10), then the pace rule (step 13) | The owner's answer to R1 |
| 5 | Clone proof and the rest of the clean-up (step 11) | A quiet PC |
| 6 | [Backlog 130 and 135](BACKLOG.md) | A next occurrence. The cause of 130 is not proven; read the captured thread stacks and the job state before any fix. For 135 read the sample times |

Details and the done criteria: [ordered requests](requests.md#to-do-in-this-order).

**Working notes from 2027-01-01**

- The owner asked to spare cc as far as possible: give work to cx. A reviewer may be of the same family as the writer, but must be a separate agent that did not write the text.
- The cx sandbox on Windows cannot run tests that use `tmp_path`. Run the touched test files yourself before the review; this found a real defect in the change for 136.
- In a worktree set `PYTHONPATH=<worktree>/src`. Otherwise tests that start a child process read the main checkout.
- The release runbook tests need Python 3.13 or later; the project environment has 3.12.
- On the lead PC another project was running long tests. Start no full suite before it reports that the load has dropped, or after checking the load yourself.

Record each stage in HANDOFF and DECISIONS, and add measurements at a release or milestone. Refresh the delivery tracker and resume at handoff.
