# Cognia handoff

## State

- Merged source of truth is Git and merge receipts. `dev` includes ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`). Full non-live suite passed there; counts and timing are in `docs/MEASUREMENTS.md`. `pyright` and live tests are NOT_RUN; nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private. Publish figures only with owner approval.
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.
- Unmerged branches (2026-12-25): `lane/docs-readme` (shorter startup docs, this handoff, the lead copy under `ops/lead/`; `dev` merged in and the lead copy refreshed, committed locally and not pushed; not yet reviewed as a lane: two reviewers through `tools/hand_lane.sh`) and `lane/deps-update` (`uv.lock` only: httpcore2/httpx2 2.18.2, regex 2026.12.23; 544 focused tests passed; two reviews approved at 92 and 95 outside the lane tools; full suite NOT_RUN).
- Lead tools changed on 2026-12-25: merge gate, review routing, repository copy with privacy gate, clone proof, retention, environment check. Two fix rounds, then an independent re-review by two reviewers approved them at 97 and 94 (first pass 85 and 87). Self-tests pass (counts in `docs/MEASUREMENTS.md` §4.3). The gate to run real lanes and merges with these tools is open. NOT_RUN with the fixed tools: a real merge, gap or dependency sync, `clone_proof.py`, the real suite-stop path. The lead copy under `ops/lead/` is stale until refreshed (the copy check reports no private data). Follow-ups: `docs/BACKLOG.md` 60-68.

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

- Clone proof on `lane/docs-readme` (2026-12-25, before the tool fixes): 7 steps pass, 1 fails. The cause in `peer_route_test.sh` (only the workspace path was rewritten into its sandbox) is fixed; rerun the proof in the clone step of Next steps. The full suite was not part of the proof.

- Host paths of the lead PC still stand in repository docs outside `ops/lead/` (`AGENTS.md`, `docs/DECISIONS.md`, `docs/MEASUREMENTS.md`, `docs/contracts/`, `docs/design/`); they were published before the privacy gate existed and the gate checks only the lead copy. Extend the gate to the whole tree and replace them with placeholders as a docs lane.

## Next steps

Strict order; each step finishes before the next starts.

1. Review and merge `lane/docs-readme`, then `lane/deps-update` (its two reviews must be re-issued in the gate's receipt form), through `tools/suite_gap.sh` under the shared host lock with one full suite; push `dev`; remove both worktrees. Never merge over a reviewer's "changes".
2. Run `python -B ops/lead/tools/clone_proof.py . dev` from a fresh clone after the merge and record the result in `docs/MEASUREMENTS.md`.
3. Apply retention (`tools/retention.py`, dry run first; 146 merged lanes were eligible) and clear the temporary folders the environment check names. Move the session guard hook source into the lead tools and its list.
4. Update uv tools and global npm tools; leave provider CLIs, Git and PeerHub as they are.
5. Owner decisions still open: publishing sealed-run aggregate figures (recommended no), knowledge-base read through snapshot export only, torch upgrade as its own lane with a GPU test, next search step, install/upgrade/external-drive checks.
6. Then the waiting items in `ops/lead/plan/TRACKER.md`.

After each step record measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
