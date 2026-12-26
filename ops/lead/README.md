# Lead working files

The [copy list](tools/git_copy.list) maps package entries to the workspace's `_pkg` folder. Workspace entries restore one level above it. The live files are the source for the copy under `ops/lead`.

- From the live tools folder, run `python -B git_copy.py --tree <WORKTREE>` to refresh the copy and prune entries dropped from the list. Before publishing, use an owner-approved deny list and follow the [public push checks](../../docs/WORKING-INSTRUCTIONS.md#efficient-delivery).
- Add `--check` to verify the copy. Exit 0 means it is current.

## Restore and continue

1. Use Windows 11, Git 2.36+, Bash 4.4+ (Git Bash on Windows), GitHub CLI 2.0+, Python 3.12+ and uv 0.7+. Clone into the workspace as `cognia` and check out `dev`. From the clone root, `uv sync --locked --extra torch` installs the locked environment and test tools. Without the torch extra, model tests are skipped.
2. From the clone root, run `python -B ops/lead/tools/git_copy.py --restore ../_pkg`. Restore keeps existing files and puts three base guides in the workspace root. It bootstraps a local roots file using [the roots template](tools/git_copy.roots.example). Set the roots for your workspace.
3. First check, from the clone root: `.venv/Scripts/python.exe -B -m pytest -q -m "not live" --rootdir .` (about 10 minutes). From the restored package folder, run `python -B tools/env_check.py --prereq`. From the clone, `python -B ops/lead/tools/clone_proof.py . dev` checks a fresh clone. See the [recorded non-live suite counts](../../docs/MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints).
4. Install PeerHub (`greatgc-flow/peerhub`) and log in to each peer (Claude, Codex, Antigravity). Set up authorized profiles, run read-only preflight for the executables, and configure local pacing and the shared suite lock before dispatch. Obtain owner approval for changes to hooks, settings or permissions. See [lane.conf](tools/lane.conf) for public defaults. To omit commit attribution, set `COMMIT_TRAILER=""` in the local private override. Any trailer used appears in public commits.
5. Read State and Next steps in [Handoff](../../docs/HANDOFF.md). Use the restored resume brief and [tracker](plan/TRACKER.md) for supporting details. Check `git log dev` against Handoff before starting a lane. Transfer unmerged work separately when authorized.

## Inputs outside Git

| Input | How to continue |
|---|---|
| Pinned models and datasets | Fetch only when authorized. Use the revisions and hashes in [Decisions](../../docs/DECISIONS.md) and the tests. |
| Synthetic meaning-search practice set and sweep runner | Ask the owner for the open set and compatible runner. See the [reproduction instructions](../../docs/MEASUREMENTS.md#7-how-to-repeat). |
| Local model server and trial script | Ask the owner and follow the trial gate in [Handoff](../../docs/HANDOFF.md). |
| Private records and archives | Ask the owner for any named input required by the task. |
| Sealed evaluation | Freeze settings and request the owner-supplied scorer for the single authorized run. |
