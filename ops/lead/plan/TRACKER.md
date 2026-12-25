# Cognia delivery tracker

Updated by the lead when a step changes; times are KST. The current session summary is in [`briefs/resume.txt`](../briefs/resume.txt), and project state is in the repository `docs/HANDOFF.md`. Historical packages, closed plans, measurements and owner decisions are preserved verbatim in [the December 2026 archive](archive/TRACKER-2026-12.md).

## Next work and waiting items

- FIRST (12-25): tool re-review DONE (97 and 94); docs-readme (`89f86bd`) and the lock update (`cadac54`) are merged. Next: `docs/HANDOFF.md` Next steps, in order. `lane/docs-step2` (`3a67dc8`) and `lane/docs-step3` (`01ce4da`) are merged; `lane/docs-step4` needs its review (R=2) and merge (Next steps 1), and no other lane starts before that. The lead-PC tool updates are done (nothing to update); a clone continues at step 2.
- No step in the previous lane chain is open. Start a new chain only after written predecessor handover, refreshed plan, independent score >=91 and a Ready line.
- Before a full suite, use `tools/suite_gap.sh HHMM 15`; it checks shared host capacity and the merge hold. Coordinate GPU and suite use.
- PeerHub 0.47.17 follow-up: when no ask is running, upgrade the venv and test one ask; plain `--json` warnings now go to stderr. Install lease follow-up is in `docs/BACKLOG.md` (POSIX-only lease outside staging).
- On an idle PC, compare the 1,000-file common-word search on `46043d2` (baseline) and `a322330` (ranked index) before considering speed work (`docs/MEASUREMENTS.md` §2.1; command: `PYTHONPATH=<WT>/src <PY> ops/lead/tools/bench/kb_scale.py N STEP`). Rebuild about 50 MB of invented text after wave 1240 and record it in `docs/MEASUREMENTS.md`.
- Model trial waits for an idle GPU: `pwsh -NoProfile -File tools/llm_trial.ps1 -Profiles gemma4-12b,gemma4-12b-std -DeadlineMin 90`, then KURE-v3 on the practice set. Hermes trial: `plan/hermes-trial/PLAN.md`, step 3 done; steps 1–2 wait for search comparison. Real link is not approved.
- Keep raw comparison artifacts, canon drafts, private audit artifacts, downloads and archives local. Never inspect sealed answers directly.

## Package checklist

1. Write requirements, analysis, design and plan with dependencies and parallel lanes.
2. Obtain an independent score >=91, with rationale and fixes for deductions; repair and rescore below threshold.
3. Get each predecessor's written handover and add the Ready line with score, base SHA and carried suffixes.
4. Show the specified red cause on the host, then green; stop on unexpected causes or setup errors.
5. Focused CI; one review for tests/docs, two for product, stored data, security or data loss.
6. Merge only through the authorized train after review; waiting lanes share one full suite.
7. Copy measured values to package docs and this tracker, matching the evidence.
8. Update HANDOFF and resume, then refresh the lead copy as assigned.
9. Archive only when no current text or live tool references the material; preserve evidence and provenance.

## Handover checklist

| Item | Record / check |
|---|---|
| Merged, pushed, worktree removed | package row and `MERGED_PUSHED` train output |
| Review follow-ups | `docs/BACKLOG.md`, with every follow-up or reason |
| Changed files and interface facts | waiting package PLAN/DESIGN against `git diff --name-only BASE dev` |
| Measurements | `docs/MEASUREMENTS.md` and this tracker equal evidence |
| Queue, resume and "State" in `docs/HANDOFF.md` | updated with the new `dev` |
| Shared host | GPU and full-suite runs coordinated before heavy work |

## Open package rows

| Package | State | Next step |
|---|---|---|
| wave-1241 | CLAIM and MEASURE merged; ROOTS, FOLDER, BACKUP, README and HONEST completed in the recorded chain | Keep remaining follow-ups in `docs/BACKLOG.md`; see archive for full history |
| wave-1244 | NEXTCMD merged; no open implementation step | Retain unrun pyright/live checks in handoff state |