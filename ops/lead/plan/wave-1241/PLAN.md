# Wave 1241 plan: lanes

Base: written on `dev` = `aa94708`, order updated on 2026-12-23 for `bc6b723`. Refresh and rescore wave-1241 after STORAGE is merged, pushed and handed over (tracker, step 5). Merged: CLAIM, MEASURE and, from other waves, source-remove, semantic-service, semantic-cli. Owned paths are relative to `cognia/`. Designs: `DESIGN.md` §1-§6. No test in this package has been run by its author.

## Order

| Lane | Waits for | Why (shared file or contract) | Can start now | Review |
|---|---|---|---|---|
| L1 CLAIM | nothing | | **merged** | R=2 |
| L2 ROOTS | 1243 ANSWERS and STORAGE | `src/cognia/application/wiring.py`; `src/cognia/cli/evidence.py` | no | R=2 |
| L3 BACKUP | L2 (after 1243 ANSWERS and STORAGE) | `src/cognia/cli/product.py`, the config writer in `kb_setup.py`; `namespace.py` from L1; `facade.py` and `STORAGE_TEXT` from STORAGE | no | R=2 |
| L4 FOLDER | L2, 1243 ANSWERS and STORAGE | `BUSY_TEXT` in `facade.py`; `src/cognia/cli/evidence.py`; `application/evidence.py`; `STORAGE_TEXT` | no | R=2 |
| L5 MEASURE | nothing | | **merged** | R=1 |
| L7 README | L2, L3, L4 | `README.md` | no | R=1 |
| L6 HONEST | L3, L4, L7 | `cli/product.py`, `cli/evidence.py`; its test needs the final verb set and README | no | R=2 |

Copy each queue block's predecessor list into its `Ready` line after scoring. Use `carried agent-answers answer-storage` for ROOTS and `carried agent-answers answer-storage private-folders` for FOLDER.

Order: L2 first, alone (L2 and L4 both edit `cli/evidence.py`). When L2 is merged and handed over, L3 and L4 run beside each other; they share no file. Then L7, then L6. A lane starts only when every lane it waits for is merged.

Cost is measured (`ANALYSIS.md` §7): 1,000 new files take about 18 minutes, once. That is accepted for a first fill, because a stopped run continues where it ended. After L4 the lead times one folder add of 1,000 files with a limit of 30 minutes. Over the limit, L4 stays merged, the size reached is written in the README, and the add cost becomes its own work item.

The six lanes of v1-gap `PLAN.md` are kept; L7 (README) is added so that the file has a named owner.

### Files shared with open lanes of waves 1237, 1239, 1243

| File | Open lanes (their order) | Wave 1241 lane | Who merges first |
|---|---|---|---|
| `src/cognia/cli/evidence.py` | 1243 STORAGE | L2, L4, L6 | STORAGE, then L2, then L4, then L6 |
| `README.md` | none (source-remove is merged) | L7 | L7 only |
| `application/facade.py` | 1243 ANSWERS, STORAGE | L3 | ANSWERS, STORAGE, then L3 |
| `storage/namespace.py` | 1243 STORAGE | L1 (merged), L3 | STORAGE, then L3 |
| `application/evidence.py` | 1243 ANSWERS, STORAGE | L4 | ANSWERS, STORAGE, then L4 |
| `application/wiring.py` | 1243 STORAGE | L1 (merged), L2 | STORAGE, then L2 |

L5 and the new files share nothing with an open lane. After STORAGE is handed over, backup maps classified faults to retryable `UNAVAILABLE` with `STORAGE_FULL_TEXT` or `STORAGE_TEXT` (L3). Folder add stops on either storage message or `BUSY_TEXT` (L4). L4 adds one read-only method to `application/evidence.py`, after 1239 semantic-service. No lane here edits `storage/publish.py`, `storage/generation.py`, `application/ingest.py` or `domain/`.

### Focused test command

`PYTHONPATH=<WT>/src D:/Engram2/workspace/cognia/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> <files>`, `<WT>` = the lane worktree. Each lane adds `tests/qualification/test_g1.py` (import layering: `cli` and `web` import only `application`, `contracts` and their own package). New CLI code imports new application modules inside functions, so that `tests/cli/test_evidence.py` `test_cli_imports` stays green.

## Lanes

### CLAIM — lane L1: one data folder for CLI and web

| Item | Content |
|---|---|
| Owned | `src/cognia/storage/namespace.py`, `src/cognia/application/wiring.py`, `src/cognia/application/facade.py`, `tests/storage/test_namespace.py`, `tests/application/test_wiring.py`, `tests/cli/test_first_run.py`, `tests/kb_user/test_one_folder.py` (new) |
| Work | `DESIGN.md` §1; C1-C7 |
| Red tests | in `test_one_folder.py`: (1) add a file, then `build_service(home.service)` — today raises `LabError` `STORAGE_UNAVAILABLE` (repro `test_h1_the_web_opens_after_a_file_was_added`). (2) make the old state with `open_namespace("lab:"+normcase(service), authorities=[(name, service/"publication.sqlite")], import_roots={})`, close, then add — today `NOT_FOUND`. (3) hold `build_service`, then add — today `NOT_FOUND`. (4) hold a `local` claim, then add — today `NOT_FOUND`, expected `UNAVAILABLE` retryable with `BUSY_TEXT` |
| Controls (green before and after) | folder bound to a third namespace stays refused; a `lab:` digest of a different folder is not adopted; a `local` claim held elsewhere stays refused; file list and file hashes equal before and after adoption except `.namespace.binding` |
| Tests to change | `test_namespace.py` `:28-56`, `:59-90`, `:93-148` (the patched `mkdir` must cover `root/"lab"`; `prepared` is `[root, root/"lab"]`; the unqualified case may leave at most an empty `lab`), `:196-210` (authority is `root/"lab"/"publication.sqlite"`); `test_wiring.py:136` (`claims == [root/"lab"]`); `test_first_run.py:30-60` (hold `lab2:` on `root/"lab"`) |
| Focused files | the four test files above, `tests/application/test_policy_config.py`, `tests/application/test_facade.py`, `tests/web/test_first_run.py`, `tests/kb_user` |
| Size | M (≤400 lines with tests) |
| Rollback | revert the commit. CLI data is untouched. A folder adopted from web-first keeps working for the CLI; the old web then refuses it, as it does a CLI-first folder today. `lab/` may stay |

### ROOTS — lane L2: a private folder by one command

| Item | Content |
|---|---|
| Owned | `src/cognia/application/private_folders.py` (new), `src/cognia/application/kb_setup.py` (new), `src/cognia/application/wiring.py`, `src/cognia/application/evidence_config.py`, `src/cognia/cli/product.py`, `src/cognia/cli/main.py`, `src/cognia/cli/evidence.py` (`open_evidence` only), `tests/application/test_private_folders.py` (new), `tests/kb_user/test_setup.py` (new), `tests/application/test_policy_config.py`, `tests/application/test_evidence_config.py`, `tests/application/test_semantic_config.py` |
| Work | `DESIGN.md` §2; R1-R8 |
| Red tests | (1) repro `test_h2_a_normal_folder_is_accepted_or_the_reason_is_named`, strengthened: `UNAVAILABLE`, message holds the folder, "writable by another account" and `kb setup`, and not the "not configured" text — today `NOT_FOUND` "Not found.". (2) `kb setup <new>` — today `SystemExit` 2 (invalid choice). (3) `web` with a data root that `publish._private` rejects (patched) — today "Private storage is unavailable." without the folder. (4) in `test_evidence_config.py`: a good entry plus a second entry with another service root and a missing import folder; `provision` for the first root returns it — today `None` |
| Controls | for (4): the second root's own request still returns `None`; a second entry whose folders exist but has `policy_epoch = 0` still disables; a private layout gives `problem() is None` and `kb ingest` still `ACCEPTED`; `icacls` output of each existing folder equal before and after setup and after a refusal (Windows); second setup leaves `service.toml` bytes; an existing broken file stays byte-equal; message of 250-character paths still passes `cks.validate("envelope.result", …)`; no account name or `S-1-` in any message |
| Tests to change | the new check runs on every successful config load, and `tmp_path` is not private on Windows (`tests/application/test_ingest.py:1241`). Older tests that load a config from it and expect success: `test_evidence_config.py` `provision` (`:33-41`) and `test_e2_fresh_cli_uses_service_file_for_init` (`:178-183`); `test_semantic_config.py` `folders` (`:9-16`); `test_policy_config.py` `test_nc1_defaults_on_missing_file_and_missing_tables` (`:69-87`), `test_nc1_evidence_start` (`:356-382`) and `policy_startup` (`:481-510`). `:178-183` runs `kb init` in a child process, which a patch in the parent cannot reach: it and `:69-87` move from `tmp_path` to the private `publication_root` fixture (`tests/storage/conftest.py`, already used at `test_evidence_config.py:186`). The others run in process and patch `private_folders.problem` to return `None`. No assertion changes. The `kb_user` `home` fixture already uses `publication_root`. The merged semantic-config lane owned `test_semantic_config.py`; no open lane does |
| Focused files | the owned tests, `tests/cli/test_product.py`, `tests/cli/test_evidence.py`, `tests/application/test_ingest.py`, `tests/application/test_evidence_read.py`, `tests/application/test_installed_read.py`, `tests/cli/test_kb_read.py`, `tests/kb_user`, `tests/web/test_knowledge_evidence.py` |
| Size | L (≤700) |
| Rollback | revert; folders and config entries that setup made stay valid |

### BACKUP — lane L3: backup, restore, rebind

| Item | Content |
|---|---|
| Owned | `src/cognia/application/kb_backup.py` (new), `src/cognia/application/kb_setup.py`, `src/cognia/application/facade.py`, `src/cognia/storage/namespace.py`, `src/cognia/cli/product.py`, `tests/cli/test_product.py`, `tests/storage/test_namespace.py`, `tests/kb_user/test_backup.py` (new) |
| Work | `DESIGN.md` §3; B1-B12; D5 of wave 1243 |
| Red tests | (1) repro `test_h3`, rewritten to `kb backup <folder>` — today `INVALID_REQUEST` (the parser requires `--destination-id`). (2) repro `test_h4` steps: copy both folders, point the config at the copies, add — expected `CONFLICT` naming `kb rebind`, then `kb rebind`, then `ACCEPTED` — today `NOT_FOUND` at the add. (3) backup, restore, rebind, search gives the same hits — today `INVALID_REQUEST`; a second case runs `build_service`, closes it, moves the folder, rebinds and runs `build_service` again (fails if `rebind` skips `lab/`). (4) fault injected in the copy; no folder at the destination — today fails at the first command. (5) settings: entry with `actor = "reader-7"`; add, backup, delete service and documents, restore, rebind: `job status` of the first add succeeds and the new entry has the same actor, scopes, root names and semantic fields — today `INVALID_REQUEST` at backup. (6) move: with the entry still in `service.toml`, rename the whole knowledge base folder, `kb rebind` on the new service folder, add a new file: `ACCEPTED`, found — today `rebind` is an invalid choice. (7) backup and restore each into an existing empty folder succeed — today fail at backup. (8) B12: destination that `publish._private` rejects — today fails at backup. (9) a knowledge base with no `lease.sqlite3` or no `capture.sqlite` yet: backup and restore succeed — today fail at backup |
| Controls | an untouched backup restores (so B4 failures are caused by the change); changed, missing and extra file each refused; `../x` and `C:/x` in the manifest refused with no write; non-empty destination unchanged; backup while a `local` claim is held is `UNAVAILABLE`; registry and `service.toml` bytes equal after restore; `lab/` absent from the backup; in (2), (3), (5), (6) assert the original folders do not exist at their old paths when the new file is added (renamed or deleted first; (2) renames the originals after copying) |
| Tests to change | `test_product.py`: drop `backup`, `restore`, `relocate` from `ROUTES` (`:26-28`) and `MUTATIONS` (`:30`); delete `test_cli_restore_requires_verify_only` (`:149-153`); `test_cli_json` (`:207-234`) uses `ROUTES["audit"]` and the `audit.result` vectors. `test_namespace.py`: `rebind_namespace` cases; its sqlite inventory (`:658-741`) must pass unchanged |
| Focused files | the owned tests, `tests/kb_user`, `tests/cli/test_evidence.py`, `tests/application/test_facade.py` |
| Size | L (≤700). If larger, split restore+rebind into a second commit of the same lane, not a second lane: they share every file |
| Rollback | revert; backups are plain folders and stay readable; a binding written by `rebind` stays valid |

### FOLDER — lane L4: add a whole folder

| Item | Content |
|---|---|
| Owned | `src/cognia/application/kb_folder.py` (new), `src/cognia/application/evidence.py` (`published_revisions` only), `src/cognia/cli/evidence.py`, `tests/kb_user/test_folder.py` (new) |
| Work | `DESIGN.md` §4; F1-F9 |
| Red tests | (1) repro `test_h5_one_command_adds_every_file_in_the_folder` — today `SystemExit` 2. (2) A, B, A: A found, B not — today `SystemExit` 2. (3) `EvidenceWorkflow.publish_capture` patched to fail for one run, run again, each file found once. (3b) second run of an unchanged folder: the capture spy is never called; a removed file still on disk is dispatched and found again. (4) hidden, junction, hard link, empty, 1,048,577 bytes, CP949 bytes: `skipped` with the reason, none in `capture.sqlite` |
| Controls | each skipped case has a plain sibling that is `added`; second run adds no generation; deleted file is `missing` and still found; single-file add gives the same data as before; only one of the two options → `INVALID_REQUEST`; a fake busy result gives `not_run` and exit 1 |
| Focused files | the owned test, `tests/cli/test_evidence.py` (guard, not edited), `tests/kb_user/test_start_messages.py`, `tests/cli/test_kb_read.py`, `tests/application/test_evidence.py`, plus source-remove's `test_kb_remove.py` once merged |
| Size | M (≤400) |
| Rollback | revert; added sources are ordinary sources |

### MEASURE — lane L5: comparable numbers

| Item | Content |
|---|---|
| Owned | `tests/kb_user/test_measure.py` (new) |
| Work | `DESIGN.md` §5; M1-M4 |
| Red tests | none can fail on `dev` for a product reason: the lane adds test code only. Its proof is the two runs below |
| Controls | without `COGNIA_MEASURE` the measurement is reported skipped and `test_reopen_keeps_hits` runs; with `COGNIA_MEASURE=1 COGNIA_MEASURE_SIZES=5` it prints one `MEASURE` line; with `COGNIA_MEASURE_LIMIT=0` it prints `MEASURE reached n=0` |
| Focused files | `tests/kb_user/test_measure.py` |
| Size | S (≤150) |
| Rollback | delete the file |

The lead runs sizes 100 and 300 after merge (1,000 is covered by the folder-add run above); a size that does not finish is reported as reached.

### HONEST — lane L6: help lists what works

| Item | Content |
|---|---|
| Owned | `src/cognia/cli/evidence.py`, `src/cognia/cli/product.py`, `tests/kb_user/test_help.py` (new) |
| Work | `DESIGN.md` §6; H1-H3 |
| Red tests | in `test_help.py`: every listed verb has help — today `doctor` and others have none; no listed verb answers `DENIED` — today `compile` does |
| Controls | a parser built in the test with one extra helped verb and no sample makes the rule fail; hidden verbs still parse (`tests/cli/test_product.py` unchanged) |
| Verbs to sample | `init`, `doctor`, `reindex`, `ingest`, `job status`, `search`, `trace`, `read`, `context`, `capabilities`, `mcp`, `setup`, `backup`, `restore`, `rebind`, plus those merged by source-remove and semantic-cli. A verb merged later adds its own sample |
| Focused files | the owned test, `tests/cli`, `tests/kb_user` |
| Size | S (≤150) |
| Rollback | revert |

### README — lane L7: from zero to backup

| Item | Content |
|---|---|
| Owned | `README.md`, `tests/kb_user/test_readme.py` (new) |
| Work | `DESIGN.md` §6 outline; H3. A docs commit by the lead (`cognia/docs/WORKING-INSTRUCTIONS.md` item 8). Depends on L2, L3, L4 and 1237 source-remove |
| Red tests | `test_readme.py`: every `cognia` line in README ```bat blocks parses with the real parser, and README holds each outline item (H3) — today the backup and folder items are missing. A made-up bad line fails the check |
| Controls | `tests/kb_user/test_quickstart.py` passes unedited (not owned by this lane): the existing ```console block is unchanged; new commands stand in ```bat or ```json blocks, which it does not run |
| Focused files | `tests/kb_user/test_quickstart.py`, `tests/kb_user/test_readme.py` |
| Size | S |
| Rollback | revert the commit |

## Audit 1225
Its report was present and was rechecked before this plan. Its one High (moved folder stops capture) is confirmed on the host and is in L3. Medium and Low findings: `ANALYSIS.md` §8.

## Owner decisions (recommended option is taken if there is no answer)

| Id | Question | Recommendation |
|---|---|---|
| D1 | `cli/evidence.py`: folder add before or after semantic-cli? | Settled: semantic-cli is merged (bc6b723); L4 is planned on top of it |
| D2 | A link or junction inside the documents folder at backup time | refuse the whole backup and name it (a copy that leaves something out is not complete) |
| D3 | Folder add skips non-UTF-8 files that the single-file command accepts | skip with `not_utf8`: they would not be searchable |
| D4 | One knowledge base per Windows account at a time (registry holds one `local` binding) | keep; `kb rebind` switches; say it in the README |
| D5 | `kb mcp` and `web` start refusals print the user's own folder on the local console | keep; nothing goes over MCP or HTTP |
