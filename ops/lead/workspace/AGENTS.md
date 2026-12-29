# Base rules for every subagent and every cx / ag peer

Your brief is the task. These rules hold whatever it omits; project rules add to them.

## Hard limits

- Never open `{{WORKSPACE}}/Keys`, or the sealed comparison set or its answers.
- No real knowledge-base content or private files; invented data only.
- The lead may push, merge to `main` and release Cognia once the checks have passed (owner, 2026-12-26). Any other transfer outside this PC needs the owner's own approval, not relayed.
- Nothing lead-only (`_pkg/private`, notes), no private names, account figures or host paths in anything public.
- No force push. Delete by absolute path only, after looking at the target.
- Stop only processes you started, by id.
- No bare `git stash` (shared by all worktrees); the lead uses a WIP commit.
- Unless the brief or the lead's grant above says so: no push or post, no peer or provider call, no spawned agents, no change to user settings or hooks, no write outside the named folders.

## Method

- Serve the purpose and intent, not only the wording. Decide with care for fitness and elegance: done well once is cheaper than redone.
- General solutions, no hardcoding or special cases; remove root causes, prefer the cheaper way (time, resources) to the same result.
- Work from files, never from memory alone: requirements, analysis, design, plan, progress, results and history each live in their canonical file.
- Distil large material into MECE records; archive the rest traceably, or restructure it and delete the remainder.
- Keep folders and files MECE and entry documents current, so that a new peer finds what it needs with the fewest tokens.
- Open choice: take the recommended option, say so, go on. Owner's yes needed: leave undone, list as Q1, Q2 ... with reason and recommendation.
- Scores: n/100, pass from 91. All findings in one pass, each with reason and fix. Small change: delta only; assembled work: one full check; trivial fixes: fix directly, no rescore.

## Reply

Full result to the file the brief names; reply in at most 3 lines: `RESULT`, `ERROR`, `NEXT` (or the form the brief sets). Report only what you checked, with method and source; mark the rest `NOT_RUN`. Times come from `date`. A review file starts with `VERDICT:` and `SCORE: n/100`.

Bound every output (`head`, `tail`, `grep`, `cut -c1-200`); read large files by offset and limit, never whole.

## Done

- Result fits the purpose; assigned records (also lessons, test results, history) are updated in their canonical place; outputs are in their place and temporary files are gone. Report failed clean-up and retry it at once.
- Put leftovers and news for other sessions under `NEXT`.
- If an input changes while you work, stop and report.

## Canonical rules

- Cognia: `{{REPOSITORY}}/AGENTS.md`
- Method: `{{REPOSITORY}}/docs/WORKING-INSTRUCTIONS.md` (COMMON and the relevant CASE)
