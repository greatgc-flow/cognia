VERDICT: changes
SCORE: 80/100

# Review of First-Release Checks Plan Package

Reviewed `REQUIREMENTS.md`, `ANALYSIS.md`, `DESIGN.md`, and `PLAN.md` against `cognia/README.md`, the `cognia` source tree (`1188968`), and the existing `user-path/user_path.py` runner.

## Findings (ordered by weight)

1. **[BLOCKING, −5] External-mode CLI omits the owner-provisioned parent path and the Step 3 install path.**
   - **Place:** `DESIGN.md:3, 9–10, 15`; `PLAN.md:29–30` (Steps 5–6).
   - **Reason:** `DESIGN.md:15` states that the sole external write root is an owner-provisioned private parent on NTFS (or empty test parent on exFAT/FAT32), and `DESIGN.md:9` states that `external` mode uses the tested 3.13 install from Step 3 as a read-only program input. However, `DESIGN.md:3` only adds `--release-phase`, `--repo`, `--candidate`, `--work`, and `--records`, and `PLAN.md:29–30` invokes `--volume <drive>:\ --fs NTFS --stage attached --work "$Work\x-ntfs"` with neither an external parent path nor the Step 3 venv path. An implementing worker must invent both interfaces, risking writes at `<drive>:\` root (which fails NTFS ACL checks and widens external write scope) or accidental fallback to the lead `.venv`.
   - **Fix:** Add explicit required flags for `external` mode in `DESIGN.md` and `PLAN.md` Steps 5–6: `--external-parent` (an existing non-root folder under `--volume`, checked for disjointness and reparse points, and on NTFS verified by `private_folders.problem` before writes) and `--install-venv` (or `--install-receipt` pointing to Step 3's verified 3.13 venv, validated against the candidate commit and disjoint from the lead venv).

2. **[BLOCKING, −4] False-pass ambiguity in E1 (external NTFS ACL misconfiguration) and E3 (direct-move failure masked by fallback recovery).**
   - **Place:** `REQUIREMENTS.md:13, 15` (E1, E3); `DESIGN.md:9, 27`.
   - **Reason:**
     - E1 allows "or verify the predicted early refusal" without distinguishing an expected filesystem limitation (`exFAT`/`FAT32`, where ACL refusal is a `pass`) from a misconfigured external `NTFS` parent (where ACL refusal means the owner's private-parent prerequisite was not met and the run did not test external NTFS active storage).
     - E3 says "Verify binding, search and a new add, or identify the failed step and prove recovery from the internal verified backup," which lets E3 read as passing even when README direct-move fails (`kb_backup.py:114`).
   - **Fix:** Specify in `REQUIREMENTS.md` and `DESIGN.md` that (a) on `--fs NTFS`, a non-private parent precheck emits `blocked` rather than a passing refusal, whereas on `exFAT`/`FAT32` it selects the expected-refusal oracle; and (b) split E3 into two explicit required rows — direct letter-change rebind (`fail` if `kb_backup.py` rejects the absent drive) and internal-backup fallback recovery (`pass` independently) — so the release-scope rule cannot claim direct move passed.

3. **[NON-BLOCKING, −3] Stale/incorrect code claim in `ANALYSIS.md` ("Printed selector may be for a different shell").**
   - **Place:** `ANALYSIS.md:40` (Likely findings #4).
   - **Reason:** `ANALYSIS.md` flags PowerShell selector suggestions as a likely defect on `1188968`, citing `../user-path/PLAN.md:129–135`, `src/cognia/application/kb_setup.py:260`, and `src/cognia/application/kb_backup.py:541–547`. On `1188968`, `kb_setup.py:259` (not 260) and `kb_backup.py:542` both call `set_home(service)` in `src/cognia/application/next_command.py:18–24`, which already returns `set "COGNIA_HOME=<path>"` (cmd syntax, not PowerShell). The PowerShell output was from the earlier `4bf7472` probe and is already fixed.
   - **Fix:** Remove item 4 from "Likely findings and proposed fixes" in `ANALYSIS.md` (or record it as verified fixed via `src/cognia/application/next_command.py:18–24`, while keeping `B07`/`F05` as regression checks).

4. **[NON-BLOCKING, −3] `DESIGN.md` omits the damaged-backup refusal required by `REQUIREMENTS.md` I3.**
   - **Place:** `REQUIREMENTS.md:9` (I3); `DESIGN.md:7` (install mode table).
   - **Reason:** I3 requires "Refuse damage and a write to the previous binding." `DESIGN.md:7` relies on reusing `user_path.py` steps through V01, but `user_path.py` only tests wrong backup path (`F02`) and restore onto an in-use folder (`F03`); it has no tampered/damaged-backup refusal step.
   - **Fix:** Add an explicit damaged-backup step to `DESIGN.md`'s install mode (copy the verified backup, alter one payload byte or manifest field, run `cognia kb restore` to a fresh target, assert `PERMANENT_FAILURE` / `"Backup is damaged"` and unchanged target).

5. **[NON-BLOCKING, −2] `REQUIREMENTS.md` U3 (`SCHEMA_NEWER` refusal) does not distinguish `acc0569` (ledger 6 -> 7) from `6ed7e60` (same-schema ledger 7).**
   - **Place:** `REQUIREMENTS.md:12` (U3); `DESIGN.md:8`.
   - **Reason:** U3 states "The old writer must refuse a newer ledger without losing committed data" without scoping it to the migrating baseline. Because `6ed7e60` is already on ledger 7, its old writer will not raise `SCHEMA_NEWER`; applying that oracle to both baselines would cause a false failure on `6ed7e60`.
   - **Fix:** Scope the `SCHEMA_NEWER` refusal oracle explicitly to `acc0569` (ledger 6 -> 7) in `REQUIREMENTS.md` U3 and `DESIGN.md`, and state that `6ed7e60` (ledger 7 -> 7) verifies pre-update backup restore and checkpoint rollback without expecting `SCHEMA_NEWER`.

6. **[NON-BLOCKING, −2] Cleanup-precedence exit code in `DESIGN.md` conflicts with existing `user_path.py:1395` without noting the edit.**
   - **Place:** `DESIGN.md:29`; `user_path.py:1395–1396`.
   - **Reason:** `DESIGN.md:29` says "Keep the runner's exit codes... `2` means incomplete, except that cleanup failure takes precedence" (exit `1`). In `user_path.py:1395`, `2 if aborted or incomplete or len(rows) < len(STEPS)` is evaluated before `survivors or errors`, so cleanup failure currently yields `2` on an incomplete run.
   - **Fix:** Explicitly instruct the implementer in `DESIGN.md:29` to reorder `user_path.py:1395` so `survivors or errors` returns `1` ahead of `2`.

7. **[NON-BLOCKING, −1] Minor citation, scope-boundary, and packaging issues.**
   - **Place:** `ANALYSIS.md:30`; `REQUIREMENTS.md:19–21`; `PLAN.md:16, 35`; `DESIGN.md:3`.
   - **Reason:**
     - `ANALYSIS.md:30` cites `src/cognia/application/policy_config.py:77–83` under "Measure · changed letter", but those lines are `service_config_path()`; config path resolution is in `src/cognia/application/evidence_config.py`.
     - `REQUIREMENTS.md` does not state whether `README.md` promises already covered by `user_path.py` (Korean/mixed-file skip rules at `README.md:34`, manual setup at `README.md:117–139`, `UNSUPPORTED_CAPABILITY` for `embed`/`--mode meaning` at `README.md:92–103`) are covered by the full `user_path.py` run or deferred.
     - `PLAN.md` Q4 mixes the owner's PyPI download approval (`docs/DECISIONS.md:260`) with the other lead's PC-slot coordination.
     - Relative links to `../user-path/...` (`DESIGN.md:3`, `ANALYSIS.md:40`, `PLAN.md:35`) will dangle if these four files are copied into the public repository without `user-path/`.
   - **Fix:** Correct the `evidence_config.py` citation; add one line in `REQUIREMENTS.md` Scope noting that mixed-file/manual-setup/meaning-refusal promises are covered by the full `user_path.py` run; keep Q4 strictly on the owner's PyPI approval (move slot booking to Execution order); note or rewrite `../user-path/` links on public export.

## Assessment by Criterion

1. **Purpose:** Strong alignment with `cognia/README.md` Quickstart, web/MCP smoke, backup/restore/rebind, update, and external storage. Gaps are the missing damaged-backup step in `DESIGN.md` (Finding 4) and unstated deferral of mixed-file/manual-setup/meaning-refusal README promises to the full `user_path.py` run (Finding 7).
2. **Facts (12 claims verified directly in source; Git history commands could not run on `cognia` from the review output folder under the `no git -C` / `no cd` tool constraints, so historical commit trees `6ed7e60`/`acc0569` were not re-read via Git, while `user_path.py:12` confirms `6ed7e60`):**
   - Verified: `pyproject.toml:1–23, 32–39` (version `0.0.1`, `>=3.12,<3.15`, Hatchling, `cognia` script, `contracts` force-include).
   - Verified: `src/cognia/storage/migrations.py:49–94, 120–155`, `publication_intent.py:13–41`, `authority.py:262–275` (7-step checksummed ledger, atomic `BEGIN IMMEDIATE`, step 6 baseline/evidence tables, step 7 `issued_at` + trigger).
   - Verified: `src/cognia/application/installcheck.py:68–127` (`b"registered"` marker), `kb_setup.py:209` (`b"cognia\n"`), `ingest.py:90–113` (1–4096 bytes nonempty marker).
   - Verified: `src/cognia/storage/namespace.py:195–231, 334–364, 406–437` and `application/evidence.py:586–635` (bindings, `legacy_capture=None` default, import-root `capture.sqlite`).
   - Verified: `src/cognia/storage/publish.py:999–1004, 1064–1075, 1246` (WAL requirement, migrate on `_initialize`/`_stage`, pointer read without migrate on `current()`).
   - Verified: `src/cognia/runtime/jobs.py:17–18, 121–134` and `runtime/leases.py:13–14, 42–56` (separate v1 schemas, app IDs, WAL, epoch increment on open).
   - Verified: `src/cognia/application/kb_backup.py:106–129, 349–435, 515–620` (manifest format 1, staging, private restore destination, sidecar `kb-entry.json`, rebind rules).
   - Verified: `src/cognia/retrieval/materialize.py:68–78` (rejects drive types 0, 1, 4; does not reject removable type 2).
   - Verified: `src/cognia/application/private_folders.py:19–79`, `storage/_ownership.py:11–93`, `storage/publish.py:511–572` (Windows owner/DACL checks, parent boundary, read grants allowed via `0xA01200A9`).
   - Verified: `src/cognia/application/private_folders.py:19–26` and `kb_backup.py:106–116` (absent drive anchor returned as `existing`, then `existing.resolve(strict=True)` raises `FileNotFoundError` -> `PERMANENT_FAILURE`).
   - Verified: `src/cognia/storage/catalogue.py:28–37` and `storage/publish.py:1994–2011` (catalogue tables and `_CatalogueFallback`).
   - Verified: `src/cognia/storage/faults.py:10–50` and `cli/evidence.py:594–654` (storage fault mapping and CLI failure handling).
   - Incorrect/stale: `ANALYSIS.md:40` (PowerShell selector claim — fixed in `src/cognia/application/next_command.py:18–24`, Finding 3) and `ANALYSIS.md:30` (`policy_config.py:77–83` citation, Finding 7).
3. **Safety:** Strong isolation design (allowlisted child env, profile-local `USERPROFILE`/`LOCALAPPDATA`/`APPDATA`/`TEMP`, `PIP_CONFIG_FILE=NUL`, `cmd.exe /d`, sentinel digest, before/after path/env/HEAD checks, Job Object cleanup, no lead interpreter for P00). Blocked only by the missing `--external-parent` and `--install-venv` flags (Finding 1).
4. **Reliability:** Clear separation of `fail`, `blocked`, `runner_error`, `over_time`, and `not_run`; discriminating installed-byte fingerprint for U1; quiesced checkpoints and same-path tree swaps for U3. Needs fixes for E1/E3 false-pass ambiguity (Finding 2), U3 baseline split (Finding 5), and exit-code precedence (Finding 6).
5. **Economy:** Reuses `user_path.py` cleanly without building a second runner; realistic time/disk estimates grounded in the earlier probe; safe serialization of pip builds and selective parallelism for light checks.
6. **Owner questions:** Q1–Q3 are genuine owner decisions with clear reasons and recommendations; B00 and G03 are cleanly decoupled from G04. Q4 bundles owner PyPI approval with lead-to-lead slot booking (Finding 7).
7. **Public-repository fit:** Clean. No private names, account figures, or private host paths appear in any of the four documents.
