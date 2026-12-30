# Cognia delivery tracker

Updated by the lead when a step changes; times are KST. The current session summary is in [`briefs/resume.txt`](../briefs/resume.txt), and project state is in the repository `docs/HANDOFF.md`. Historical packages, closed plans, measurements and owner decisions are preserved verbatim in [the December 2026 archive](archive/TRACKER-2026-12.md).

## Next work and waiting items

- NEXT: refresh and verify the tools mirror, then complete Group II tool fixes. Score HE7R’s state design before code. HE8 awaits the knowledge-base inputs; its Windows withdrawal exercise awaits HE7R. The launcher still needs Hermes facts and R7 gates live runs. Step 11 clone proof and the rest of its scope stay open.
- Hermes trial: DONE (2026-12-27 and 28). All hypotheses pass or are measured; H2 failed at first and passed in the repeat with a limit of three searches (`e608130`). Results: `plan/hermes-trial/PLAN.md`. The plan for the real link: see NEXT (the earlier 96/100 no longer applies to the assembled plan). Merged lanes are in Git history.
- Open steps, their order and what waits for the owner: `docs/requests.md`. Release checks: guide `plan/user-path/RELEASE-RUN.md`, plan `plan/release-checks/PLAN.md`; last run on `51912f4` (row wave-1245 below).
- Start a new chain only after written predecessor handover, refreshed plan, independent score >=91 and a Ready line.
- Before a full suite, use `tools/suite_gap.sh HHMM 15`; it checks shared host capacity and the merge hold. Coordinate GPU and suite use.
- Tool updates: at a clean-up at once (owner, 2026-12-27; `docs/DECISIONS.md`, "Updates at a clean-up"). Documented pins stay, shared stores and environments wait until idle, PeerHub until `peerhub update --plan` shows no block; versions are under Open issues in `docs/HANDOFF.md`. Install lease follow-up is in `docs/BACKLOG.md` (POSIX-only lease outside staging).
- Search-speed package: DONE with C1 (items 2A and 2D included). Gate 1 accepted on merged `dev` `e44bb06`, SS-1 to SS-10 pass; no separate C2 stage was needed because both items of section 2 (2A and 2D) went in with C1; record in `plan/search-speed/PLAN.md` section 5 and `plan/results/gate1/`. Harness follow-ups are listed there.
- Separate older item, not part of the search-speed package and not a prerequisite of it (the package reuses the kept corpus and rebuilds nothing): rebuild about 50 MB of invented text after wave 1240. CLOSED 2026-12-26 without the full run. The pilot in `docs/MEASUREMENTS.md` held file count at two (60 or 8,000 body lines per file). Both captures of 8,000 body lines succeeded in process on the 120 s capture-request path. Individual capture times were not measured. Standalone large-file ingest behavior is NOT_RUN. The marginal estimate of 13.8 ms per line applies to those layouts, which generated one durable receipt per ingested line plus a completion receipt per file. The 50 MB figures (about 3.1 h and about 800,000 receipt files) are marked INFERRED. The lead closed the item because the added evidence from the full run did not justify about three hours of shared host time. Plan, score and pilot records are in `plan/rebuild-50mb/PLAN.md` and `plan/results/rebuild-50mb/`. The product follow-up (ingest cost per line) is a row in `docs/BACKLOG.md`.
- Model trial DONE 2026-12-26 (`pwsh -NoProfile -File tools/llm_trial.ps1 -Profiles gemma4-12b,gemma4-12b-std -DeadlineMin 90`, exit code 0 after waiting about 71 min for a free host): both profiles 9 of 10 in each of two runs, the same case 8 failing in all four; report `plan/llm-trial/RESULT.md`, figures in `docs/MEASUREMENTS.md` section 3. KURE-v3 on the practice set is deferred and the item is closed with `e5-small`. The 2026-12-26 lead decision under the owner's standing order to take the recommended option is recorded in `docs/DECISIONS.md`. No download or trial run took place. The unscored draft stays on the lead PC and is not copied to the repository. Reopening requires the owner's request and a plan score of at least 91/100 before any step.
- Keep raw comparison artifacts, canon drafts, private audit artifacts, downloads and archives local. Never inspect sealed answers directly.

## Package checklist

1. Write requirements, analysis, design and plan with dependencies and parallel lanes.
2. Obtain an independent score >=91, with rationale and fixes for deductions; repair and rescore below threshold.
3. Get each predecessor's written handover and add the Ready line with score, base SHA and carried suffixes.
4. Show the specified red cause on the host, then green; stop on unexpected causes or setup errors.
5. For shipped modules, include repository guards in the first focused run. Use one seat for documents and product slices, two at assembly and for safety, data loss and release output. Private one-shot tools require a real run and tests.
6. Merge only through the authorized train after review; waiting lanes share one full suite.
7. Record stage outcomes in HANDOFF and DECISIONS, and milestone or release measurements in MEASUREMENTS.
8. Update HANDOFF and resume, then refresh the lead copy as assigned.
9. Archive only when no current text or live tool references the material; preserve evidence and provenance.

## Handover checklist

| Item | Record / check |
|---|---|
| Merged, pushed, worktree removed | package row and `MERGED_PUSHED` train output |
| Review follow-ups | `docs/BACKLOG.md`, with every follow-up or reason |
| Changed files and interface facts | waiting package PLAN/DESIGN against `git diff --name-only BASE dev` |
| Milestone and release measurements | `docs/MEASUREMENTS.md` matches receipts |
| Queue, resume and "State" in `docs/HANDOFF.md` | updated with the new `dev` |
| Shared host | GPU and full-suite runs coordinated before heavy work |

## Open package rows

| Package | State | Next step |
|---|---|---|
| wave-1241 | CLAIM and MEASURE merged; ROOTS, FOLDER, BACKUP, README and HONEST completed in the recorded chain | Keep remaining follow-ups in `docs/BACKLOG.md`; see archive for full history |
| wave-1245 | DONE: lane A `dev` `8d970f2`, lane B in `plan/user-path`; release checks passed on `51912f4` (`plan/user-path/results-1230/RERUN.md`); backlog 94 closed | Before a release: the checks again (shipped code changed, backlog 104), 3.12 and 3.14, external drive |
| wave-1244 | NEXTCMD merged; no open implementation step | Retain unrun pyright/live checks in handoff state |
| hermes-link | Slices A, B and C DONE. A: HL0 `2e14ca6` (93, 97), HR1 `596db75` after one fix round (`b8ec3a3`; 95, 98; suite 4,384 passed, 5 skipped, 28 deselected), plan `plan/hermes-reader/PLAN.md` (76, 90, 100). B: HR2 `98d09db` (lane `4d43917`, no fix round; 92, 98; suite 4,400 passed, 5 skipped, 28 deselected), plan `plan/hermes-serve/PLAN.md` (68, 89, 100). C: HR3 `4f10776` (lane `1c66d94`, one fix round `a84c5b0`; 95, 99; suite 4,418 passed, 5 skipped, 28 deselected), plan `plan/hermes-withdraw/PLAN.md` (79, 95). Kit (`lane/hermes-kit` `a23e05f`) withdrawn, unmerged; `plan/hermes-link` is a draft for later slices, nothing dispatched | Lead: kit branch and worktree (backlog 101); next slice plan when step 9 is taken up again (backlog 102); leftovers need the owner's administrator session (99) |
| HE2B | DONE on `dev` at `bd1c4ad`. Selection by grade and part integrity. | — |
| HE3 | DONE on `dev` at `1adc208`. Decision store, including withdrawal history and restore confirmation. | — |
| HE4 | DONE on `dev` at `10875a3`. Withheld-name audit and safe labels. | — |
| HE5 | DONE on `dev` at `ca07a62`. Citation and locator audit. | — |
| HE6A | DONE on `dev` at `aa47d49`. Repeated withholding until the audited set stabilizes. | — |
| HE6B | DONE on `dev` at `aa47d49`. Bound audit report and six-field handoff. | — |
| HE7 | DONE on `dev` at `aa47d49`. First publication from a source checkout with 11 fault controls. | — |
| X1 | DONE on `dev` at `aa47d49`. Both HE67 lane seats approved the assembled tip `e3b0af7`; no separate check. | — |
| HE7R | OPEN. Replacement, withdrawal, retirement and recovery | Score a state design after the tools mirror and Group II fixes, then implement and verify. |
| HE8 | WAITING. Invented-layout Git checkout and reader exercise on Windows (NOT_RUN) | Prepare from the knowledge-base inputs when available; withdrawal waits for HE7R. |
