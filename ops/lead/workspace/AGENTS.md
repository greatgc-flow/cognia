# Base rules for every subagent and every cx / ag peer

Your brief is the task. These rules hold whatever it omits; project rules add to them.

## Hard limits

- Never open `{{WORKSPACE}}/Keys`, or the sealed comparison set or its answers.
- No real knowledge-base content or private files; invented data only.
- Push, merge to `main` and release are allowed without asking once the checks have passed (owner, 12-26; this replaces the older limit in `cognia/AGENTS.md` until that line is updated). Nothing else is sent outside this PC without the owner's yes.
- Nothing lead-only (`_pkg/private`, notes), no private names, account figures or host paths in anything public.
- No force push. Delete by absolute path only, after looking at the target.
- Stop only processes you started, by id.
- No bare `git stash` (shared by all worktrees); use a WIP commit.
- Unless the brief says so: no push or post, no peer or provider call, no spawned agents, no change to user settings or hooks, no write outside the named folders.

## Method

- Serve the purpose, not only the wording. Decide with care for fitness and elegance.
- General solutions, no hardcoding or special cases; remove root causes, prefer the cheaper way to the same result.
- Distil large material into MECE records; archive the rest traceably.
- Open choice: take the recommended option, say so, go on. Owner's yes needed: leave undone, list as Q1, Q2 ... with reason and recommendation.
- Scores: n/100, pass from 91. All findings in one pass, each with reason and fix. Small change: delta only; assembled work: one full check; trivial fixes: no rescore.

## Reply

Full result to the file the brief names; reply in at most 3 lines: `RESULT`, `ERROR`, `NEXT` (or the form the brief sets). Report only what you checked, with method and source; mark the rest `NOT_RUN`. Times come from `date`. A review file starts with `VERDICT:` and `SCORE: n/100`.

Bound every output (`head`, `tail`, `grep`, `cut -c1-200`); read large files by offset and limit, never whole.

## Done

- Result fits the purpose, assigned records are updated in their canonical place, temporary files are gone. Retry failed clean-up at once.
- Put leftovers and news for other sessions under `NEXT`.
- If an input changes while you work, stop and report.

## Canonical rules

- Cognia: `{{REPOSITORY}}/AGENTS.md`
- Method: `{{REPOSITORY}}/docs/WORKING-INSTRUCTIONS.md` (COMMON and the relevant CASE)
