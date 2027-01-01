# Lead working files

The [copy list](tools/git_copy.list) maps package entries to the workspace's `_pkg` folder. Workspace entries restore one level above it. The live files are the source for the copy under `ops/lead`.

- From the live tools folder, run `python -B git_copy.py --tree <WORKTREE>` to refresh the copy and prune entries dropped from the list. Before publishing, use an owner-approved deny list and follow the [public push checks](../../docs/WORKING-INSTRUCTIONS.md#efficient-delivery).
- Add `--check` to verify the copy. Exit 0 means it is current.

## Restore and continue

Read State and Next steps in [Handoff](../../docs/HANDOFF.md) and follow its [pause rule](../../docs/HANDOFF.md#decisions). Clone with `git clone -b dev https://github.com/greatgc-flow/cognia`.

1. Use Windows 11, Git 2.36+, Bash 4.4+ (Git Bash on Windows), GitHub CLI 2.0+, Python 3.12+ and uv 0.7+. Clone into the workspace as `cognia`, check out `dev` and compare `git log` with Handoff. From the clone root, `uv sync --locked --extra torch` installs the locked environment and test tools. Without the torch extra, model tests are skipped.
2. From the clone root, run `python -B ops/lead/tools/git_copy.py --restore ../_pkg`. Restore keeps existing files and puts the provider entry files and `PEER_BASE.md` in the workspace root. It bootstraps a local roots file using [the roots template](tools/git_copy.roots.example). Set the roots for your workspace.
3. First check, from the clone root: `.venv/Scripts/python.exe -B -m pytest -q -m "not live" --rootdir .` (about 10 minutes; on a PC shared with other sessions only after step 4, the pre-suite check in the [tracker](plan/TRACKER.md) and in an agreed idle window). From the restored package folder, run `python -B tools/env_check.py --prereq`. From the clone, `python -B ops/lead/tools/clone_proof.py . dev` checks a fresh clone. See the [recorded non-live suite counts](../../docs/MEASUREMENTS.md#42-full-non-live-suite-count-progression-selected-checkpoints).
4. Install PeerHub (`greatgc-flow/peerhub`) and log in to the authorized peers used by your seats. Set up authorized profiles, run read-only preflight for the executables, and configure local pacing and the shared suite lock before dispatch. Obtain owner approval for changes to hooks, settings or permissions. See [lane.conf](tools/lane.conf) for public defaults. To omit commit attribution, set `COMMIT_TRAILER=""` in the local private override. Any trailer used appears in public commits.
5. Check `git log dev` against Handoff before starting a lane. The [resume brief](briefs/resume.txt) points to current work. The [tracker](plan/TRACKER.md) has delivery checkpoints. For unmerged work see the next section.

### An unmerged lane

- Handoff names the branch and the approved commit. If the local branch is missing, create it for the merge tools: `git branch lane/NAME origin/lane/NAME`. Compare the commit, then `git worktree add .worktrees/NAME lane/NAME` if the worktree is missing.
- The merge gate reads the review receipts in `_pkg/briefs` of the PC where the reviews ran; they are not in Git. Where they are present, the approvals hold for the same commit. Where they are missing: write the lane's ownership brief again from its plan (`tools/BRIEF_TEMPLATES.md`), then from `_pkg` run `bash tools/lane_reci.sh NAME` and one new review round, `bash tools/lane_review.sh NAME 2 'EVIDENCE'`.
- From `_pkg`, `bash tools/merge_lane.sh NAME 'MESSAGE'` runs the full suite and merges only when it passes; it ends with `MERGED_PUSHED`. When a suite hold is set, `tools/suite_gap.sh HHMM 15` opens a slot (pre-suite check in the [tracker](plan/TRACKER.md#next-work-and-waiting-items)).

## Inputs outside Git

| Input | How to continue |
|---|---|
| Pinned models and datasets | Fetch only when authorized. Use the revisions and hashes in [Decisions](../../docs/DECISIONS.md) and the tests. |
| Synthetic meaning-search practice set and sweep runner | Ask the owner for the open set and compatible runner. See the [reproduction instructions](../../docs/MEASUREMENTS.md#7-how-to-repeat). |
| Local model server and Hermes install | Ask the owner. On the lead PC, use the [trial plan and its trial approval](plan/hermes-trial/PLAN.md) and check the [Q10 approval](../../docs/DECISIONS.md#exporter-split-and-decisions-store-owner-decision-2026-12-30) and [R7 for the separate live run](../../docs/requests.md#collected-for-the-next-start). |
| Release runbook | Ask the owner for the `release-1/runbook/` package. Follow the [release guide](plan/user-path/RELEASE-RUN.md) and use Python 3.13 or later for the runbook tests. |
| Step 13 routing package | Ask the owner for the `cc-pace-gate` package listed in [Requests](../../docs/requests.md#to-do-in-this-order). |
| Private records and archives | Ask the owner for any named input required by the task. |
| Sealed evaluation | Freeze settings and request the owner-supplied scorer for the single authorized run. |
