# Lead working files (copy)

A copy of the files that the lead needs to continue the work: tools, plans of open packages, the tracker, the lane queue, briefs and measured results. The live files are in `_pkg/` next to the repository on the lead's PC; `ops/lead/X` is `_pkg/X`. Do not edit here: edit the live file and copy again.

- Copy: `python -B D:/Engram2/workspace/_pkg/tools/git_copy.py --tree <worktree>`. Which files: `tools/git_copy.list`. The run stops when a file holds private data; session links become `session_SET_ME`.
- Check: the same command with `--check` (exit 0 = the copy is current).

## Continue on another PC or after a loss

1. Needed: Windows 11, Git with Git Bash, Python 3.12 or newer (`pyproject.toml`), and `uv`. Clone the repository to `D:/Engram2/workspace/cognia` and check out `dev`. In the clone, `uv sync --locked --extra torch` creates `.venv` with the locked versions and the test tools (it downloads packages; without `--extra torch` the model tests are skipped). First check: `.venv/Scripts/python.exe -B -m pytest -q -m "not live" --rootdir .` (about 10 minutes; expected counts in `docs/MEASUREMENTS.md`, delivery section).
2. Restore the files from the root of the clone (the script is part of the clone): `python -B ops/lead/tools/git_copy.py --restore D:/Engram2/workspace/_pkg`. Files that exist are kept. The tools expect the folders `D:/Engram2/workspace/_pkg` and `D:/Engram2/workspace/cognia`; for other folders search and replace these two paths in `tools/`, `briefs/` and `plan/`.
3. `tools/lane.conf` is complete without private values. Values that must not be in the clone go into `private/lane.private.conf`, which it reads last: the owner's limit for new `cx` lanes (`CX_PACE_CAP=N`; without it 0) and, only if your harness asks for a session line in commits, your own `COMMIT_TRAILER`. The tools write that text word for word into public commits: only use trailer text approved for public commits (attribution lines that your harness requires count as approved). Keep all other session links and private identifiers in `private/`, outside `COMMIT_TRAILER`.
4. Read "Now", "To do" and "State" in `docs/HANDOFF.md` for the current next step. Use `briefs/resume.txt` and `plan/TRACKER.md` for supporting details.
5. Check Git for a lane branch. If the branch is missing, restart from the first phase after checking the plan and `briefs/queue.txt` against the handoff. The restart commands in `briefs/resume.txt` assume the original worktrees still exist.
6. Work that needs something from outside Git waits until it is there: see the next section.

Peers (Claude, Codex, Antigravity) are called through PeerHub (`greatgc-flow/peerhub`); install it and log in to each of them first.

## Only on the lead's PC

| What | Needed for | How a successor gets it |
|---|---|---|
| Model files and downloads (`downloads/`) | live tests, meaning search | download again; names and hashes in `docs/DECISIONS.md` and the tests |
| Practice set for meaning search (72 questions on invented documents) | the practice run of the built search; the sweep with `tools/semantic_bench.py` | ask the owner for the open synthetic practice set; its form is in `docs/MEASUREMENTS.md`, reproduction section |
| `private/search/run_cognia.py` (asks the shipped command line all questions of a set; word search only so far) | the sweep and, extended, step 2 of "To do" | ask the owner, or write it again: what it must do is in `docs/HANDOFF.md`, "Notes to the steps" |
| Local model server and its trial script | the model trial | the owner's own installation; not part of Cognia |
| `private/` (search material, pacing notes, names that the copy replaces) | the lead's daily work | ask the owner; `git_copy.py` refuses a copy without `private/git_copy.names`, so write a new one |
| `archive/`, older plans (`plan/kb-fit`, `plan/PLAN_DETAILED.md`), raw audit logs (`HOST-*`) | history only | not needed to continue |

Unmerged worktrees are also only there.

## Owner-supplied evaluation inputs

After freezing the settings, request the owner-supplied scorer and access for the one sealed run.
