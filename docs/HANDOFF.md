# Cognia handoff

## State

- Merged source of truth is Git and merge receipts. `dev` includes ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`), the docs-readme lane (`89f86bd`), the lock update (`cadac54`) and the docs-state lane (`8294fcd`, current tip). Full non-live suite passed there; counts and timing are in `docs/MEASUREMENTS.md` §4.2. `pyright` and live tests are NOT_RUN; nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private and the aggregate figures are not published (owner decision of 2026-12-25, `docs/DECISIONS.md`).
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- No product lane is open (2026-12-25). `lane/docs-readme` (two reviewers: 86 and 83 with changes, then 100 and 96) and `deps/deps-update` (the lock-only branch at the tip of `lane/deps-update`; the remote has only `lane/deps-update`; 98 and 95) were merged through `tools/hand_lane.sh` and one gap of `tools/suite_gap.sh`; each candidate passed the full non-live suite (`docs/MEASUREMENTS.md` §4.2). `lane/docs-state` (88 and 90 with changes, then 98 and 96) was merged the same way as `8294fcd`. The docs-only branch `lane/docs-step2` carries this state update and still needs its review and merge.
- Lead tools changed on 2026-12-25: merge gate, review routing, repository copy with privacy gate, clone proof, retention, environment check. Two fix rounds, then an independent re-review by two reviewers approved them at 97 and 94 (first pass 85 and 87). Self-tests pass (counts in `docs/MEASUREMENTS.md` §4.3). The gate to run real lanes and merges with these tools is open. Run with the fixed tools on 2026-12-25: two hand-lane merges (one lane, one dependency merge with sync) in one suite gap, `clone_proof.py` (8 pass, 0 fail on `cadac54`; the full suite is not part of the proof) and `retention.py --apply` (148 merged lanes, 3,416 files archived, 0 errors). NOT_RUN: the real suite-stop path. The lead copy under `ops/lead/` is refreshed with each docs lane and passes the copy check. Follow-ups: `docs/BACKLOG.md` 60-68.

## How to continue

1. Clone/check out `dev`; confirm current branch and compare Git history to this state. `main` remains the 2026-12-12 baseline and is not changed absent release approval.
2. Follow `ops/lead/README.md` to install/restore lead files. In clone, `_pkg/X` maps to `ops/lead/X`; local private files are not in Git.
3. Read `ops/lead/briefs/resume.txt`, then open work and handover steps in `ops/lead/plan/TRACKER.md`. Read working rules before a lane; consult decisions, measurements or backlog only as needed.
4. Continue first open authorized step. No prior approval needs repeating. New work requires written handover, refreshed plan, score >=91 and Ready line. Before full suite, follow tracker pre-suite check and coordinate host/GPU.
5. On Windows, use Python 3.12+, Git/Git Bash and uv. Install/restore and test commands are in `ops/lead/README.md`; downloads are required for optional torch/model checks.

## Decisions

- External canon authority and approved recommendations: `docs/DECISIONS.md`, “External canon” and “Approved recommendations”.
- Meaning search settings and frozen-run policy: `docs/DECISIONS.md`, “Search by meaning”; evidence in `docs/MEASUREMENTS.md` §§1.1, 6 and `ops/lead/plan/wave-1239/`.
- Lane ordering, 91-point Ready gate and review counts: `docs/WORKING-INSTRUCTIONS.md` and `ops/lead/plan/TRACKER.md`.
- Search speed work waits for an idle-PC measurement: `docs/BACKLOG.md` 44.

## Open issues

- External-drive backup, install and upgrade checks remain NOT_RUN.
- Common-word search measured 4.89 s on a busy PC at 1,000 files; target and follow-up are in `docs/BACKLOG.md` 44.
- Browser walkthrough time pending; smaller reviewer follow-ups are in `docs/BACKLOG.md`; unmeasured items are in `docs/MEASUREMENTS.md` §8.
- Local model trial needs the lead PC installation and idle GPU. Hermes trial steps 1–2 wait on search comparison; step 3 is done. See tracker and `ops/lead/plan/hermes-trial/PLAN.md`.
- Owner decisions still needed before real data access or external transfer. Do not open sealed comparison answers.

- Host paths of the lead PC still stand in repository docs outside `ops/lead/` (`AGENTS.md`, `docs/DECISIONS.md`, `docs/MEASUREMENTS.md`, `docs/contracts/`, `docs/design/`); they were published before the privacy gate existed and the gate checks only the lead copy. Extend the gate to the whole tree and replace them with placeholders as a docs lane.

## Next steps

Strict order; each step finishes before the next starts. Steps marked (Lead PC) need the working files of the lead PC: a session that has only a clone leaves them open here and continues at the first step without the mark (step 4); no later step depends on them.

1. (Lead PC) Review (documents) and merge `lane/docs-step2` (this state update and the guard hook source in `ops/lead/tools/`) through `tools/hand_lane.sh` and `tools/suite_gap.sh`; refresh the lead copy first.
2. (Lead PC) Finish the clean-up (done on 2026-12-25: merged branches and worktrees, old backups, review scratch, finished temporary folders; guard hook source, settings and tests moved into the lead tools and the copy list). Left: record the carried facts of the two clean-up reports in `docs/BACKLOG.md`, `docs/DECISIONS.md` and the lessons file, then delete the reports and the environment-audit folder; drop retention protections that no longer have a reason; rerun the environment check.
3. (Lead PC) Update uv tools and global npm tools; leave provider CLIs, Git and PeerHub as they are.
4. Owner decisions of 2026-12-25 are in `docs/DECISIONS.md` ("Approved recommendations", 2026-12-25); none is open. Work they allow: the idle-PC search measurement (the next search step). The install, upgrade and external-drive checks run once before a release: they are a release gate and do not come before the tracker work of step 5. A torch upgrade is only its own planned lane with a GPU test.
5. Then the waiting items in `ops/lead/plan/TRACKER.md`.

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
