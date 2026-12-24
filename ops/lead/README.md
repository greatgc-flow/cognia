# Lead working files (copy)

A copy of the files that the lead needs to continue the work: tools, plans of open packages, the tracker, the lane queue, briefs and measured results. The live files are in `_pkg/` next to the repository on the lead's PC; `ops/lead/X` is `_pkg/X`. Do not edit here: edit the live file and copy again.

- Copy, from the live `_pkg/tools` folder: `python -B git_copy.py --tree <worktree>`. Which files: `tools/git_copy.list`. Local paths are replaced by tokens and the run checks for private data before copying. It also removes copied files that the list no longer names.
- Check: the same command with `--check` (exit 0 = the copy is current).

## Continue on another PC or after a loss

1. Needed: Windows 11, Git 2.36 or later with Git Bash (Bash 4.4 or later on PATH), GitHub CLI (`gh`) 2.0 or later, Python 3.12 or later (`pyproject.toml`) with pytest for the tool tests, and `uv` 0.7 or later. Clone the repository to `<workspace>/cognia` and check out `dev`. In the clone, `uv sync --locked --extra torch` creates `.venv` with the locked versions and the test tools (it downloads packages; without `--extra torch` the model tests are skipped). First check: `.venv/Scripts/python.exe -B -m pytest -q -m "not live" --rootdir .` (about 10 minutes; expected counts in `docs/MEASUREMENTS.md`, delivery section).
2. Restore the files from the root of the clone (the script is part of the clone): `python -B ops/lead/tools/git_copy.py --restore <pkg folder>`, where `<pkg folder>` is `<workspace>/_pkg`. Files that exist are kept; the base documents go to the workspace root. The first restore writes the local paths to `<pkg folder>/private/git_copy.roots` (names and meaning: `tools/git_copy.roots.example`). Then, from the restored `_pkg` folder, `python -B tools/env_check.py --prereq` lists what is still missing. To prove a clone end to end, run `python -B ops/lead/tools/clone_proof.py . dev` from its root.
3. `tools/lane.conf` has public defaults. Put local pacing settings or a custom `COMMIT_TRAILER` in `private/lane.private.conf`, which it reads last. The tools copy the trailer into public commits, so use public attribution only.
4. Read "Now", "To do" and "State" in `docs/HANDOFF.md` for the current next step. Use `briefs/resume.txt` and `plan/TRACKER.md` for supporting details.
5. Check `git log dev` against the "Now" section of `docs/HANDOFF.md` before starting a lane.
6. Work that needs something from outside Git waits until it is there: see the next section.

Peers (Claude, Codex, Antigravity) are called through PeerHub (`greatgc-flow/peerhub`); install it and log in to each of them first.

## Only on the lead's PC

| What | Needed for | How a successor gets it |
|---|---|---|
| Model files and downloads (`downloads/`) | live tests, meaning search | download again; names and hashes in `docs/DECISIONS.md` and the tests |
| Practice set for meaning search (72 questions on invented documents) | the practice run of the built search; the sweep with `tools/semantic_bench.py` | ask the owner for the open synthetic practice set; its form is in `docs/MEASUREMENTS.md`, reproduction section |
| `private/search/run_cognia.py` (asks the shipped command line all questions of a set; word search only so far) | the sweep and, extended, step 2 of "To do" | ask the owner, or write it again: what it must do is in `docs/HANDOFF.md`, "Notes to the steps" |
| Local model server and its trial script | the model trial | the owner's own installation; not part of Cognia |
| `private/` (search material, pacing notes, the local path table `git_copy.roots`) | the lead's daily work | ask the owner; a restore writes a default `git_copy.roots`, correct its optional paths for this PC |
| `archive/`, older plans (`plan/kb-fit`, `plan/PLAN_DETAILED.md`), raw audit logs (`HOST-*`) | history only | not needed to continue |

Unmerged worktrees are also only there.

## Owner-supplied evaluation inputs

After freezing the settings, request the owner-supplied scorer and access for the one sealed run.
