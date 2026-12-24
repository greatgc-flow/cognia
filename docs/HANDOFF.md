# Cognia handoff

## State

- Merged source of truth is Git and merge receipts. `dev` includes ANSWERS, STORAGE, ROOTS, TIE-ORDER, BACKUP, FOLDER, README, HONEST and NEXTCMD (`6ed7e60`). Full non-live suite passed there; counts and timing are in `docs/MEASUREMENTS.md`. `pyright` and live tests are NOT_RUN; nothing released.
- Waves 1243, 1241 and 1244 are complete. Whole user path ran on merged product (`docs/MEASUREMENTS.md` 2.4); M04 diagnostic remains. Install, upgrade and external-drive checks are NOT_RUN.
- Meaning-search practice measurement and one sealed run are complete; sealed results remain private. Publish figures only with owner approval.
- External canon remains read/propose only. Real knowledge-base files and private documents are not approved; synthetic data only.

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

## Next steps

Use the tracker’s current open/waiting items and strict order. At present no prior lane-chain step is open: prepare a new plan only when its work is ready, then obtain handover, score and Ready line. Optional idle-PC timings and local model trial can proceed when resources allow. Record new measurements and decisions in their canonical docs, then update tracker, resume and this handoff.
