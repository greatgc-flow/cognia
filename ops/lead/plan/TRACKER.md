# Cognia delivery tracker

Updated by the lead when a step changes; times are KST. The current session summary is in [`briefs/resume.txt`](../briefs/resume.txt), and project state is in the repository `docs/HANDOFF.md`. Historical packages, closed plans, measurements and owner decisions are preserved verbatim in [the December 2026 archive](archive/TRACKER-2026-12.md).

## Next work and waiting items

- Hermes trial: steps 1 to 3 done, and the smaller tool schemas are merged (`f1aee19`, `plan/schema-size/`). Step 4 allowed 2026-12-27; its short trial found that a model cannot see our field types nor the reason of a refusal: lane `schema-inline` (`plan/schema-inline/`) is approved (`2e0f5b3`) and not merged. Paused by the owner on 2026-12-27; order for later: `docs/HANDOFF.md` Next steps. Merged lanes are in Git history.
- No step in the previous lane chain is open. Start a new chain only after written predecessor handover, refreshed plan, independent score >=91 and a Ready line.
- Before a full suite, use `tools/suite_gap.sh HHMM 15`; it checks shared host capacity and the merge hold. Coordinate GPU and suite use.
- Tool updates wait for a moment without running sessions; at a clean-up they are updated at once (owner, 2026-12-27), PeerHub only when `peerhub update --plan` shows no block; versions are under Open issues in `docs/HANDOFF.md`. Install lease follow-up is in `docs/BACKLOG.md` (POSIX-only lease outside staging).
- Search-speed package: DONE with C1 (items 2A and 2D included). Gate 1 accepted on merged `dev` `e44bb06`, SS-1 to SS-10 pass; no separate C2 stage was needed because both items of section 2 (2A and 2D) went in with C1; record in `plan/search-speed/PLAN.md` section 5 and `plan/results/gate1/`. Harness follow-ups are listed there.
- Separate older item, not part of the search-speed package and not a prerequisite of it (the package reuses the kept corpus and rebuilds nothing): rebuild about 50 MB of invented text after wave 1240. CLOSED 2026-12-26 without the full run. The pilot in `docs/MEASUREMENTS.md` held file count at two (60 or 8,000 body lines per file). Both captures of 8,000 body lines succeeded in process on the 120 s capture-request path. Individual capture times were not measured. Standalone large-file ingest behavior is NOT_RUN. The marginal estimate of 13.8 ms per line applies to those layouts, which generated one durable receipt per ingested line plus a completion receipt per file. The 50 MB figures (about 3.1 h and about 800,000 receipt files) are marked INFERRED. The lead closed the item because the added evidence from the full run did not justify about three hours of shared host time. Plan, score and pilot records are in `plan/rebuild-50mb/PLAN.md` and `plan/results/rebuild-50mb/`. The product follow-up (ingest cost per line) is a row in `docs/BACKLOG.md`.
- Model trial DONE 2026-12-26 (`pwsh -NoProfile -File tools/llm_trial.ps1 -Profiles gemma4-12b,gemma4-12b-std -DeadlineMin 90`, exit code 0 after waiting about 71 min for a free host): both profiles 9 of 10 in each of two runs, the same case 8 failing in all four; report `plan/llm-trial/RESULT.md`, figures in `docs/MEASUREMENTS.md` section 3. KURE-v3 on the practice set is deferred and the item is closed with `e5-small`. The 2026-12-26 lead decision under the owner's standing order to take the recommended option is recorded in `docs/DECISIONS.md`. No download or trial run took place. The unscored draft stays on the lead PC and is not copied to the repository. Reopening requires the owner's request and a plan score of at least 91/100 before any step. The standalone note checker for Hermes step 3 (`plan/hermes-trial/PLAN.md`) is complete. No Hermes trial run has taken place. The search comparison that steps 1 and 2 waited for is complete (lexical result in the archive row "C2 search comparison"; the sealed run was done once, `docs/MEASUREMENTS.md` section 1.2), so steps 1 and 2 (invented base, plumbing run against a fake endpoint on 127.0.0.1, no model) are planned in `plan/hermes-trial/STEP12.md` (scored 100/100 on 2026-12-26) and the fake endpoint `plan/hermes-trial/fake_openai_tool_server.py` passes its self-check. Section 6 of that plan gives the full start gate. The owner must approve the trial and its residual risks, confirm the exact live-home path, and confirm that live Hermes and all scheduled or automatic starts will stay idle throughout the trial. Step 4 needs the local model and step 5 (checks and report, no model) follows it. Real link is not approved.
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
