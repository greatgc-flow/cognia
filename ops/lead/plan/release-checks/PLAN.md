# First Cognia release checks

| Check | Status | Next dependency |
|---|---|---|
| B00 · Install | NOT_RUN | Reviewed runner extension, Windows Python minors and package access |
| G03 · Upgrade | NOT_RUN | Reviewed runner extension and the two historical source snapshots |
| G04 · External drive | NOT_RUN | Owner-provided media and the passing 3.13 install receipt |

Planning reference `dev` at `1188968`. No release or tag. The owner requires one run of all three checks before fixing release scope (`docs/DECISIONS.md:238,276–282`). Review round 1 scored the prior draft 80/100.

## Owner decisions and USB steps

The owner decides Q1 and Q2 together with release scope. Neither decision blocks runner work or the install and upgrade checks.

- **Q1. Which licence?** Recommend MIT for a permissive release that allows reuse and redistribution with the copyright and licence notice retained.
- **Q2. Which version?** Recommend `0.1.0` to distinguish the first public release from the `0.0.1` development snapshots and signal that the interface is still evolving.
- **Q3. USB drive.** On 2026-12-28 the owner agreed to attach a USB drive when asked once the plan is ready. If only one filesystem is available, choose NTFS. It covers active storage, portable bundles, reconnect and changed-letter recovery. Release text for untested exFAT and FAT32 says “Active storage and backup portability on this filesystem are unverified.”
- **Q4. May the worker download packages from PyPI into throwaway test environments only?** The owner answers yes or no. Recommend yes so the documented source install can resolve build and runtime dependencies.

The owner handles these USB steps in order, including any Windows permission prompts.

1. Set aside a spare USB drive with an existing NTFS volume if available. Use existing exFAT or FAT32 media too if available.
2. When asked, attach each available test volume. Give the worker its letter and an empty non-root test folder with 128 MiB free. On NTFS, use a private folder with qualifying ancestors.
3. When the worker closes handles and asks, safely eject the NTFS drive.
4. Reconnect it at the original letter when asked.
5. After the reconnect check, assign the same volume an unused letter and leave the old letter absent. Leave it attached through cleanup.

## Execution order

The commands below are for the implementing worker. `$Repo` is the absolute local repository path, `$Runner` the reviewed `user_path.py`, `$Work` a new qualified parent for case roots, and `$Candidate` the full frozen commit. `$Volume` and `$ExternalParent` identify the verified volume and supplied parent. `$InstallReceipt` is the path to the passing 3.13 receipt emitted by step 3. Every release-mode command below also takes `--repo $Repo --candidate $Candidate --records "$Work\evidence"`. Use a new record subdirectory per invocation. Literal README commands run in the isolated cmd child.

Before steps 3–4, book a 35-minute install/upgrade slot with the other lead and obtain the Q4 decision. Book a separate 15-minute scripting slot for steps 5–6 and coordinate USB changes outside the slot where practical.

The reference PC has two internal NTFS SSD volumes and no attached external drive. Use either qualified internal volume for the control. It cannot supply external-drive evidence. Use pip via the venv for the README checks. The available uv does not substitute for the documented install.

| Step | Dependency and command | Time and disk estimate | Slot or owner |
|---|---|---|---|
| 1. Freeze inputs and extend the runner | Record `git -C "$Repo" status --short --branch`, `git -C "$Repo" rev-parse "$Candidate"`, `git -C "$Repo" tag --list`, and ancestry checks with `git -C "$Repo" merge-base --is-ancestor 6ed7e60 "$Candidate"` and the same for `acc0569`. Implement [DESIGN](DESIGN.md), check the command bindings against the candidate README, and obtain independent review at 91/100 or more before the run. Prepare source snapshots from local Git with `git -C "$Repo" archive --format=zip --output="<work>\src-<commit>.zip" <commit>`. Extract with `Expand-Archive -LiteralPath "<work>\src-<commit>.zip" -DestinationPath "<work>\src\<case>"`. Smoke the harness with `py -3.13 -I -B "$Runner" --help` and synthetic result rows for deliberate refusal, bad JSON, timed-out child and missing medium. | 2–4 hours of implementation and review estimate. Up to 1 GiB for archives and extracted trees, estimate from several source copies. | No heavy slot for review. Stage source copies before the slot. |
| 2. Check launchers and isolation | Step 1. Run `py -0p` and each of `py -3.12 --version`, `py -3.13 --version`, `py -3.14 --version`. Where uv installed a version, `py -3.<minor>` does not find it: pass its absolute path with `--python` and record it as the tested interpreter, separate from the launcher evidence. Verify the run parent, free disk and sanitized child environment per [DESIGN](DESIGN.md#files-and-isolation). Freeze the requirement table and case oracles before starting. | 1 minute and negligible disk, estimate. Allow 8 GiB free internal (source trees, multiple venvs, cache and build headroom) and 128 MiB free in each external test parent (small fixture, two bundle copies and staging). Confirm actual sizes during the run. | Before slot. Owner only if an interpreter or writable root needs provisioning. |
| 3. B00 and local Windows journey | Steps 1–2 and authorized package access. Run `py -3.13 -I -B "$Runner" --release-phase install --minor 3.13 --work "$Work\i313"`, then the 3.12 and 3.14 cases with their minor and separate roots. Each install uses `py -3.<minor> -m venv .venv`, `".venv\Scripts\python.exe" -m pip install .`, `call ".venv\Scripts\activate.bat"` and `python -m pip check`. Run README setup, ingest and search with each installed launcher. On 3.13 run I1–I3 and save the passing install receipt for G04. | 8–15 minutes total estimate. Allow 2 GiB for three venvs, cache and builds. First installs can take 1–5 minutes per minor with downloads, compared with seconds per local CLI command in the earlier probe. | Use install/upgrade slot. One resolver/build at a time. Independent light CLI smokes can overlap the next build if the PC stays responsive. |
| 4. G03 upgrade and rollback | Steps 1–2 and a passed candidate 3.13 install from step 3. Run `py -3.13 -I -B "$Runner" --release-phase upgrade --baseline 6ed7e60 --work "$Work\u7"` and repeat with `--baseline acc0569 --work "$Work\u6"`. Install and seed each old snapshot using its own commands. Record search/trace, checkpoint both baselines and verify the backup for `6ed7e60`. Stop clients. In the existing activated venv run `python -m pip install --upgrade .` from the candidate source, then `python -m pip check`. Read the ledger before search, after search and after the first migrating operation. Verify history, new writes and rollback per U1–U3. If the candidate version differs, also compare the Quickstart baseline with the pinned `0.0.1` planning snapshot in a fresh case to exercise same-version pip replacement. | 10–18 minutes estimate for control venvs, cached installs and migration/rollback. Allow 2–3 GiB for venvs, checkpoints and builds. Keep ordinary scripted groups near a minute and record any longer reliable bound. | Same PC slot. Alternate Python installs and upgrade builds share one build queue. G04 can wait. |
| 5. G04 attached, per filesystem | Step 3 receipt and attached media. Run `py -3.13 -I -B "$Runner" --release-phase external --volume "$Volume" --fs NTFS --external-parent "$ExternalParent" --install-receipt "$InstallReceipt" --stage attached --work "$Work\x-ntfs"`. For available exFAT and FAT32 media, repeat with matching `--fs`, volume, parent and separate work roots. Run E1–E2 and save the NTFS fixture and verified internal backup for step 6. | 1–3 minutes per volume, estimate from small-file ingest and backup/restore plus refusal probes. Allow 128 MiB per volume and 256 MiB internal. | External slot as needed. Owner attaches media. Independent light cases can overlap on qualified volumes with distinct roots. |
| 6. G04 detach, reconnect and letter change | Step 5 NTFS. Close handles before the owner changes the device. Run `py -3.13 -I -B "$Runner" --release-phase external --volume "$Volume" --fs NTFS --external-parent "$ExternalParent" --install-receipt "$InstallReceipt" --stage "$Stage" --work "$Work\x-ntfs"` per stage. Set `$Stage` to `absent` after eject and `returned` after reconnect, both with the original volume and parent paths. For `relettered`, give both paths the new letter. Run E4 across eject and reconnect. After the letter change, check the bundle digest and run E3a and E3b independently. | About 1 minute per scripted stage, plus 5–15 minutes owner time, estimate. Reuse step 5 disk allowance. | Owner for device changes. Scripts run unattended within each stage. Release the slot during waits. |
| 7. Assemble evidence and close | Check written summaries with `Get-Content -LiteralPath "<phase-records>\summary.txt" -TotalCount 60` and rerun the read-only Git status from step 1. Map every row to requirements and the exact candidate, verify cleanup and redact the public copy. Resolve adverse results through the rule below. | 15–30 minutes estimate for review and close. Under 50 MiB for retained logs and small fixture evidence, excluding checkpoint and cache. | No heavy slot. Owner decision only where release scope or an unmet mandatory check needs it. |

Timing basis for local steps is the earlier user-path probe, which recorded the slowest mixed ingest at 2.81 s and backup/restore at 1.61/1.08 s. These runs add real install builds, historical environments and physical transitions. Start with the slot estimates above. If another scheduled slot is needed, request a window three times the measured remaining work per the repo's working instructions. [User-path probe](../user-path/PLAN.md#probe-replay-and-runner-corrections)

Only the pip subprocesses in steps 3–4 may access package hosting, including Hatchling's isolated build environment. Give these subprocesses `PIP_CONFIG_FILE=NUL`, the explicit `https://pypi.org/simple` index, a run-owned `PIP_CACHE_DIR=<work>\cache\pip`, and no inherited extra index or model credentials. Permit PyPI and its package-file host only. Retain the pip report and cache between attempts. Cached packages can still require index requests; if a repeat must be offline, prepare the exact dependency and build wheels during the authorized package window and use a local wheelhouse with `PIP_NO_INDEX=1` and `PIP_FIND_LINKS`. Record that repeat as such. This is a runner option. The README source install is the gate.

One recorded pass through each check per frozen candidate is the goal. Stop and preserve evidence on failure. Repeat a blocked phase after the missing input arrives, or rerun affected cases after a harness or product fix. Keep past results. A change to the candidate, dependencies, upgrade data path, or user instructions under test needs a review of which earlier evidence still applies.

## Release scope rule

The worker is done when the three results, each platform/filesystem row and its evidence, cleanup state and any release decision required are recorded. The lead can finish and review B00 and G03 while G04 waits for the owner.

For the frozen release, publish only the Windows versions, upgrade starting points, filesystem roles and recovery paths that pass the relevant checks. A clean measured refusal can define a documented limit. A failed literal Quickstart, stale installed code, lost history, unsafe write or unsuccessful recovery blocks the affected release claim until fixed and checked. A blocked or missing external check leaves the owner's three-check gate open unless the owner explicitly revises that gate. Record the licence and verified source-install scope, exclude Hermes, and freeze the README and release notes against the passing evidence.

## Review round 1

| Finding | Disposition | Where |
|---|---|---|
| 1. External inputs | Applied | DESIGN modes and preflight, PLAN steps 3, 5–6 |
| 2. Filesystem and recovery pass conditions | Applied | REQUIREMENTS E1–E3b, DESIGN modes and outcomes, PLAN steps 5–6 |
| 3. Selector output | Applied | ANALYSIS selector regression, DESIGN install mode |
| 4. Damaged backup | Applied | DESIGN install mode |
| 5. Old-writer refusal | Applied | REQUIREMENTS U3, DESIGN upgrade mode, PLAN step 4 |
| 6. Cleanup exit precedence | Applied | DESIGN outcomes |
| 7. Citation, scope and Q4 | Applied | ANALYSIS changed-letter row, REQUIREMENTS Scope, PLAN Q4 and execution order |
| 7. Public link changes | Declined | `user-path/` is included by `tools/git_copy.list:92–93`. |
