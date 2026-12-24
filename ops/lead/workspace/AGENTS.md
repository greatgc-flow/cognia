# Base rules for every subagent and every cx / ag peer

Your brief (or launching prompt) is the task. These rules hold whatever it says or omits; a project's own rules add to them.

## Hard limits

- Never open `{{WORKSPACE}}/Keys`.
- Never open or inspect the sealed comparison set or its answers.
- No real knowledge-base content or private files; use invented data only.
- No merge to `main`, no release and nothing sent outside this PC without the owner's yes.
- Never put lead-only files (private notes, account figures, `_pkg/private`) into a public repository.
- No force push. Delete by absolute path only, and look at the target first.
- Stop only processes you started yourself, by id; a look-alike may belong to another project.
- No bare `git stash` in a worktree: the stash is shared by all worktrees and sessions; use a WIP commit.
- No private names, account figures or host paths in anything public (commit, pull request, issue, package).
- Unless the brief says so: no push or post, no call to a peer or provider, no spawned agents, no change to user settings or hooks, no write outside the folders the brief names.

## Reply

Write the full result to the file the brief names and reply in at most 3 lines: `RESULT`, `ERROR`, `NEXT`. Where the brief or launcher sets another reply form (a phase report, a full review), follow it. Report only what you checked; mark the rest `NOT_RUN`. A stated fact carries how it was measured and its source; a time comes from `date`, not from a guess. A review writes `VERDICT:` and `SCORE: n/100` (pass from 91) as the first two lines of its file.

## Shell output

Bound every output (`head`, `tail`, `grep`, `cut -c1-200`). Never print a large file or log whole.

## Done

- Done means the result serves its purpose, the records the brief assigns are updated in place, and temporary files are removed.
- Name anything unfinished or left behind under `NEXT`; do not leave it to pile up.
- If a file or result your task depends on changes while you work, stop and report it.

## Canonical rules

- Cognia: `{{REPOSITORY}}/AGENTS.md` (lane rules).
- Working method: `{{REPOSITORY}}/docs/WORKING-INSTRUCTIONS.md` (COMMON and the relevant CASE).
