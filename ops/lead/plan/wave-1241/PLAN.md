# Wave 1241 plan: lanes

Base: clean cognia `dev` at `3eb5841`. Paths in test invocations and ownership are relative to the product worktree. This refresh made no test runs.

## Order and shared files

Merged. CLAIM is `72a1b5a` and MEASURE is `6a3f777`. ANSWERS and STORAGE are handed over below.

| Open lane | Waits for | Shared surface | Review |
|---|---|---|---|
| L2 ROOTS | Independent score of at least 91 and lead start gate on this base | CLI evidence/product and web startup, evidence configuration and local opener | 2 |
| L4 FOLDER and L3 BACKUP | ROOTS merged, pushed and handed over | Separate code/test ownership. FOLDER owns `cli/evidence.py` and its two application evidence methods. BACKUP owns `cli/product.py`, `kb_setup.py`'s writer, `facade.py` and `namespace.py`. Both consume the shared local opener and merged error texts. | 2 each |
| L7 README | FOLDER and BACKUP merged and handed over | Lead owns README in a docs-only commit. L7 owns the executable parser check for the same candidate. | 1 |
| L6 HONEST | README merged and handed over | `cli/product.py` and `cli/evidence.py` after both feature lanes. HONEST samples the final parser. | 2 |

Before FOLDER and BACKUP start, hand over ROOTS' local exception format, `check_local_folders` behavior, stale-entry rules and config writer signature. FOLDER's `published_revisions` and capture-expiry handling are distinct from STORAGE's `_search_hybrid`. BACKUP's new move exception belongs before the generic `NotFound` catch. Use the mounted client and installation behavior already on this base. No lane edits `storage/publish.py`, `storage/generation.py`, `application/ingest.py` or `domain/`.

### ANSWERS and STORAGE handover

**ANSWERS, merged at `9707b6a`** (`5ceb8b5`, `404de73`). Preserve `Facade.execute/_execute/_failure/_public_result/_recovery_text`, `request_fields.describe`, `warnings.make_room/bound_message`, `LocalEvidence.search_modes/_search/_warn_missing_files/_search_hits/_pack` and MCP `_input_schema/_grant/serve`. Named query snapshots are authorized and pins are rechecked after raw refs are authorized. Canonical denials/misses carry empty warnings. The merged timeout fix handles unknown admission timeout text. The predecessor record reports 1,045 passed, 1 skipped and 1 deselected on `tests/application tests/mcp`. Targeted controls are `tests/application/test_agent_answers.py`, `tests/mcp/test_stdio_agent.py` and `tests/application/test_source_remove.py`.

| Wire result | Text and behavior on the merged base |
|---|---|
| `DENIED` / `NOT_FOUND`, HTTP 403/404, nonretryable | `Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server.` / `Not found.` Named/refusal details stay subject to authorization. |
| `INVALID_REQUEST`, HTTP 400, nonretryable | `Invalid request. Check: {field paths}.` or `Invalid request.` Authorized named capabilities gets `Invalid request. Check: snapshot (capabilities takes "latest" only).` |
| `SNAPSHOT_EXPIRED`, HTTP 410, nonretryable | `This snapshot is unavailable. Send snapshot "latest" and search again.` or `The server's pinned snapshot is unavailable. Ask the operator to restore or update the pin.` Expired lease at admission gives `The service lease expired. Ask the operator for a fresh lease.` |
| `TIMEOUT`, retryable / HTTP 504 | `The request ran out of time. Server time is {UTC stamp}. Send a deadline_at later than that`, then ` and at most {cap} ms after it` for a capped query, then a period. Append ` Ask the operator for a fresh lease.` when the lease deadline passed. This stays the remote guidance when FOLDER adds local ingest wording. |
| `BUDGET_EXHAUSTED`, HTTP 400, nonretryable | Query admission uses `Over a service limit.` plus the clock sentence and optional `Set budget.max_fanout to at most {cap}.` Capture content reports UTF-8 bytes and the limiting byte budget with an alternative capture route. Read points to `budget.max_bytes`. Context points to `payload.max_tokens`, `budget.max_tokens`, `budget.max_bytes`, a narrower query or `payload.strict=false` if supported. Exact builders are `facade.py:58-67,267-315`. No change to budget handling. |
| `CONFLICT` on capture key reuse, HTTP 409, nonretryable | `This --idempotency-key was already used for different content. Use a new --idempotency-key.` A previously removed source keeps the merged same-key removal refusal. |
| `REDACTED` | `Secret-like values replaced with [REDACTED]: {count}.` Retain one notice, 100 warnings max, 512-character warning and 2,048-character error bounds (`facade.py:162-177`). MCP and web retain server-granted parameters, redaction and request admission. |
| `SOURCE_FILE_MISSING` | `File {relative path} is no longer in import root {root_id}; run kb remove to drop it.` Grouped at the warning cap: `{count} files are no longer in import root {root_id}; run kb remove to drop them.` |

**STORAGE, merged at `3eb5841`** (`0ef0bdb`, `9a95105` in `commits.txt`). The live shared methods are `wiring.build_service/storage_error/load_evidence_config`, `evidence_config.resolve_config_path/_folder/provision/diagnose`, `application.evidence.open_evidence/_search_hybrid`, `cli.evidence.open_evidence/_serve_mcp/_dispatch_storage_text/run/_reindex/_remove` and `Facade.execute`. `open_evidence` keeps `preserve_storage_faults=True` for the CLI; the default programmatic open still returns no evidence for a classified config read fault. Native storage codes reach the classifier before generic permission within the OS/SQLite branch.

| Class or guard | Merged text and wire behavior |
|---|---|
| `STORAGE_FULL_TEXT` | `A drive used by the knowledge base is full or over its quota. Free space, then retry the same request.` |
| `STORAGE_TEXT` | `Reading or writing storage failed. Check the knowledge base and import drives, then retry the same request.` |
| `STORAGE_LOCKED_TEXT` | `A knowledge base or import file is locked. Close the program using it, then retry the same request.` |
| `STORAGE_DAMAGED_TEXT` | `A knowledge base database could not be read. Ask the operator to check or restore it, then retry the same request.` |
| `BUSY_TEXT` | `The knowledge base is busy (another cognia command is writing). Retry when it has finished.` |
| `UNFINISHED_TEXT` | `Processing did not finish. Retry the same request. If it repeats, check free space on the drive that holds the knowledge base.` |

The six rows are retryable CKS `UNAVAILABLE` / HTTP 503. Lab busy is retryable `BUSY` at stage `request`, with `Cognia is already running on this data root (another cognia command or cognia web). Close it, then retry.` and action `Close the other cognia window, or use a different --data-root.` Lab classified startup is retryable `STORAGE_UNAVAILABLE` at stage `startup` with the corresponding full/I/O/locked/damaged text and action respectively `Free space on the drive, then start again.`, `Check the drive, then start again.`, `Close the program using the file, then start again.`, or `Check or restore the database, then start again.` The plain private-folder lab fallback is nonretryable `STORAGE_UNAVAILABLE` with `Private storage is unavailable.` and `Use the default --data-root under your user profile or fix private directory permissions.`

On this base `Facade.execute` catches `Refused → NamespaceBusy → NotFound → IncompleteReceipt → IdempotencyConflict → TimeoutError → (OSError, sqlite3.Error) → ValueError → _Rejection` (`facade.py:222-252`). In the OS/SQLite branch, classified faults win over `QualifiedCaptureIOError` fallback and then ordinary `PermissionError` denial. Unclassified exceptions retain the current boundaries. `namespace._record` qualifies its `.new` stage, checks length, flushes and fsyncs before replace. `_claim` keeps its reservation and ownership order. A classified capture fault preserves the old published pointer and the durable source/key/outbox identity. Retry with the same bytes and key plus a fresh deadline. Receipt recovery repairs a missing batch from a matching completion marker. Broken required search reads fail; optional vector reads keep lexical hits and `CHANNEL_UNAVAILABLE`. FOLDER stops on busy or any of the four classified storage texts. `UNFINISHED_TEXT` remains a per-file failure.

Use `test_storage_full.py`, `test_source_remove.py`, `test_dispatch.py` and `test_namespace.py` as the merged STORAGE regression owners. No executed STORAGE focused counts were present in the allowed predecessor plan; this refresh reports none. Deferred STORAGE follow-ups stay deferred, including combined cleanup failures and exhaustive native ACL/engine-root probes. Install fix `548202f` already handles competition, staging cleanup, lease reopen, transfer reuse and Stop in `lab/artifacts/install.py`, `lab/artifacts/store.py` and `tests/application/test_qw2_wiring.py`. ROOTS adds no install, receipt, first-binding, publication or facade changes.

### Focused test command

For lane implementation, set `$wt` to the lane worktree and `$testFiles` to the exact paths in its list. Run red and green on Windows from that worktree.

```powershell
$env:PYTHONPATH = "$wt/src"
$paths = foreach ($testFile in $testFiles) { Join-Path $wt $testFile }
& D:/Engram2/workspace/cognia/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider -m "not live" --rootdir $wt $paths
```

## Lanes

### ROOTS — lane L2

Ready ROOTS: score 100, base 3eb5841, carried agent-answers answer-storage

| Field | Value |
|---|---|
| Owned | `src/cognia/application/private_folders.py` (new), `src/cognia/application/kb_setup.py` (new), `src/cognia/application/evidence_config.py`, `src/cognia/application/evidence.py`, `src/cognia/cli/evidence.py`, `src/cognia/cli/main.py`, `src/cognia/cli/product.py`, `tests/application/test_private_folders.py` (new), `tests/kb_user/test_setup.py` (new), `tests/application/test_evidence_config.py`, `tests/application/test_evidence.py` (two fixtures only) |

**Source owned.** `src/cognia/application/private_folders.py` and `src/cognia/application/kb_setup.py` (new), `src/cognia/application/evidence_config.py` (entry scan and diagnostics), `src/cognia/application/evidence.py` (local opt-in opener only), `src/cognia/cli/evidence.py` (opening, top-level refusal handling and MCP startup), `src/cognia/cli/main.py` (web startup), `src/cognia/cli/product.py` (setup and local folder refusal). No edits to wiring or storage.

**Tests owned.** `tests/application/test_private_folders.py` and `tests/kb_user/test_setup.py` (new), `tests/application/test_evidence_config.py` (R8 and fixture migration). ROOTS owns both required existing-test edits. Move only `test_e2_reader_cli_denies_ingest_before_opening_capture` (`:136`) and `test_e2_fresh_cli_uses_service_file_for_init` (`:178`) to a private config fixture using `publication_root` and the existing `entry` helper. Leave their assertions, namespaces and lack of a marker unchanged. The parent cannot patch an ACL seam for the fresh CLI child. The real local reader must reach its existing DENIED. `test_semantic_config.py` and `test_policy_config.py` directly use the unchanged default opener; no fixture bypass or edits. The synthetic `load_local_config` fixtures in `test_evidence.py` and `test_semantic_search.py` keep their call signature and already use private roots. Existing valid web, product and MCP fixtures stay unchanged. `test_cli_imports` still sees no adapters when the local opener is replaced.

**Fixtures.** New kb tests use `home` for an existing configured layout (`tests/kb_user/conftest.py:55-66`) or use the same `publication_root` and `_publication_run` fixtures with a fresh isolated `namespace._REGISTRY` and `COGNIA_SERVICE_CONFIG` outside the proposed service/roots. Create a marker and a small UTF-8 file where capture is required. For refusals patch `publish._private` only on the named directory and forward all other calls. For Windows ACL equality use the DACL SDDL or `icacls` output on the same original paths, before and after; reading ACLs is sufficient. For web use real `build_service`/claim and mock only the owned lab builder/host as in `test_one_folder.py:19-23` or `test_storage_full.py:949-960`, plus recording replacements for comparison and `serve`. Use a fake jobs store with a close that releases its attached ownership. Patch a private test home for display and retain the isolated registry. No listeners, model installation or network.

| Test and requirements | What fails on the base and what must pass |
|---|---|
| T1 `test_setup_starts_single_file_workflow` (R1, R3) | `kb setup` is an unknown verb. Run via `main` with isolated config/registry and an absent Unicode/space folder. Validate the generic CKS result and exact selected paths and template defaults. Apply the returned home, write `notes.txt`, run the printed single-file capture and search, expect `ACCEPTED` and the hit. Assert no binding, capture DB or publication DB before ingest and unchanged ACLs on all fixture directories that already exist. |
| T2 `test_setup_repeat_and_second_root_keep_bindings` (R5–R7) | Unknown setup verb. First set up and ingest on A, then run setup on A again and on B. A returns `config_written: false` and identical TOML/marker bytes. B appends and preserves A's TOML prefix, prints the switch note and changes no registry bytes. B capture remains refused by the merged binding check. A's hit remains accessible. |
| T3 `test_setup_refuses_bad_config_or_unsafe_destination` (R3, R6) | Unknown setup verb. Cases: malformed TOML, config inside new import folder, incompatible existing selected entry, unrelated nonempty folder, alias, and rejected directory ACL. Compare original bytes/ACLs and sentinels. For atomicity use a valid existing TOML and a destination-specific failing `os.replace` on the config only. Verify prior bytes, no config stage and success after clearing the fault. A valid old config plus append is covered in T2/T8. |
| T4 `test_kb_folder_refusal_has_one_local_remedy` (R2–R4) | Real `home` fixture. ACL refusal at service root yields `NOT_FOUND` for capture today, while `kb init` and the valid `doctor` envelope without that write proceed. Parametrize service and import paths across valid ingest/search/init, reindex/embed/remove and a valid product audit request from `tests/cli/test_product.py`. Assert exactly `UNAVAILABLE`, retryable true, CKS-valid error, one message with the component, predicate reason and command; no unconfigured text, config value, SID or additional ACL identity. Clear the patch and check normal qualified capture, existing role denial, and unchanged explicitly unconfigured output in focused guards. |
| T5 `test_web_rejected_data_folder_says_where_to_set_up` (R2, R4) | Real startup with ACL rejection at selected root gives generic `Private storage is unavailable.` today. Both aliases exit 1 with only the local advice, no stdout and zero calls to `serve`. A qualified root starts; `jobs` on the refused root retains its existing generic wording. |
| T6 `test_web_and_mcp_refuse_bad_import_before_serving` (R2, R4) | Valid config and marked import with targeted ACL rejection. Today web reaches `serve` and MCP reaches `anyio.run`. Afterwards assert exit 1, empty stdout, one exact stderr line with the respective startup code and advice, no server entry, and released lab ownership. Clear the injection and restart on the same root. Include a classified I/O case using `STORAGE_TEXT` on the same CLI startup boundary, exercising the merged config-I/O controls unchanged. |
| T7 `test_running_clients_keep_folder_failures_generic` and `test_folder_probe_reports_the_boundary` (R2–R4) | Running-client control is green today. Publish one hit first. With a pre-existing app via `create_app` and an established in-memory MCP session (`tests/mcp/test_stdio_agent.py` helpers), reject the import root during search and check canonical `NOT_FOUND` / `Not found.` without path, ACL identity or advice. Keep session/gate checks. The new unit probe fails on the absent helper on this base. Import that helper inside its test so collection leaves the public-route reds runnable. Cover strict flags on folder and parent, ancestor flags above, a symlink/junction at a component without following it, and ACL-false, ordinary permission versus one classified fault. Check the 120-character display/usable command with a synthetic long path. Use a real directory symlink where permitted, otherwise synthetic reparse stat on a private child. |
| T8 `test_other_disconnected_import_does_not_disable_service` and `test_setup_appends_with_disconnected_import` (R6, R8) | Write one good entry and a distinct otherwise valid entry whose import folder is renamed. Today `provision` returns `None` for both and CLI returns `UNAVAILABLE` with `INVALID_CONFIG_TYPE: evidence.import_roots`. Afterward check live init/search on A, successful fresh setup C and byte-prefix retention, then reconnect B and load it. While B is missing its own CLI request still has the same diagnostic. Separately keep current failures for `policy_epoch=0` on B, duplicates, stale entry's other bad import, and access/classified faults on probe. Set up and locate the dirs with real TOML from the same fixture. BACKUP exercises rebind with the shared loader in its move/restore tests. |

Budget roughly 500–650 lines including tests. Implement T4–T6 with the read-only probe and local entry points, T8 with the shared scan, then T1–T3 with the writer. Record each baseline result and rerun the whole focused list after implementation. Two reviewers check refusal precedence, redaction, directory qualification, config/marker safety and binding non-mutation. Reverting ROOTS leaves created private folders and valid config files usable; reverting R8 restores the old loading behavior for disconnected entries. No on-disk format changes.

**ROOTS focused files, in order**

`tests/kb_user/test_setup.py` `tests/application/test_private_folders.py` `tests/application/test_evidence_config.py` `tests/application/test_policy_config.py` `tests/application/test_semantic_config.py` `tests/application/test_storage_full.py` `tests/application/test_agent_answers.py` `tests/application/test_evidence.py` `tests/application/test_installed_read.py` `tests/cli/test_product.py` `tests/cli/test_evidence.py` `tests/cli/test_first_run.py` `tests/cli/test_kb_read.py` `tests/cli/test_kb_semantic.py` `tests/kb_user/test_start_messages.py` `tests/kb_user/test_one_folder.py` `tests/web/test_first_run.py` `tests/web/test_knowledge_evidence.py` `tests/mcp/test_stdio_agent.py` `tests/qualification/test_g1.py`

### BACKUP — lane L3: backup, restore, rebind

| Item | Content |
|---|---|
| Owned | `src/cognia/application/kb_backup.py` (new), `src/cognia/application/kb_setup.py`, `src/cognia/application/facade.py`, `src/cognia/storage/namespace.py`, `src/cognia/cli/product.py`, `tests/cli/test_product.py`, `tests/storage/test_namespace.py`, `tests/kb_user/test_backup.py` (new) |
| Work | `DESIGN.md` §3; B1-B12; D5 of wave 1243 |
| Red tests | (1) `kb backup <folder>` against a set-up private fixture — today `INVALID_REQUEST` (the parser requires `--destination-id`). (2) moved layout: copy both folders, point the config at the copies, add — expected `CONFLICT` naming `kb rebind`, then `kb rebind`, then `ACCEPTED` — today `NOT_FOUND` at the add. (3) backup, restore, rebind, search gives the same hits — today `INVALID_REQUEST`; a second case runs `build_service`, closes it, moves the folder, rebinds and runs `build_service` again (fails if `rebind` skips `lab/`). (4) fault injected in the copy; no folder at the destination — today fails at the first command. (5) settings: entry with `actor = "reader-7"`; add, backup, delete service and documents, restore, rebind: `job status` of the first add succeeds and the new entry has the same actor, scopes, root names and semantic fields — today `INVALID_REQUEST` at backup. (6) move: with the entry still in `service.toml`, rename the whole knowledge base folder, `kb rebind` on the new service folder, add a new file: `ACCEPTED`, found — today `rebind` is an invalid choice. (7) backup and restore each into an existing empty folder succeed — today fail at backup. (8) B12: destination that `publish._private` rejects — today fails at backup. (9) never-ingested setup, with neither `lease.sqlite3` nor `capture.sqlite` and no import publication database: backup and restore succeed with those databases absent — today fail at backup |
| Controls | B12: patch `publish._private` to reject the external destination subtree only. Back up populated data, restore into private storage and verify the hits and cleanup. Spy on database opens and assert no qualified SQLite connection under the external path. Repeat the snapshot cleanup check on a byte-copy fault. An untouched backup restores (B4 control); changed, missing and extra file each refused; `../x` and `C:/x` in the manifest refused with no write; non-empty destination unchanged; backup while a `local` claim is held is `UNAVAILABLE`; registry and `service.toml` bytes equal after restore; `lab/` absent from the backup; in (2), (3), (5), (6) assert the original folders do not exist at their old paths when the new file is added (renamed or deleted first; (2) renames the originals after copying) |
| Tests to change | `test_product.py`: drop `backup`, `restore`, `relocate` from `ROUTES` (`:26-28`) and `MUTATIONS` (`:30`); delete `test_cli_restore_requires_verify_only` (`:149-153`); `test_cli_json` (`:207-234`) uses `ROUTES["audit"]` and the `audit.result` vectors. `test_namespace.py`: `rebind_namespace` cases; its SQLite connection/database inventory must pass unchanged |
| Focused files | the owned tests, `tests/kb_user`, `tests/cli/test_evidence.py`, `tests/application/test_facade.py` |
| Size | L (≤700). If larger, split restore+rebind into a second commit of the same lane, not a second lane: they share every file |
| Rollback | revert; backups are plain folders and stay readable; a binding written by `rebind` stays valid |

### FOLDER — lane L4: add a whole folder

| Item | Content |
|---|---|
| Owned | `src/cognia/application/kb_folder.py` (new), `src/cognia/application/evidence.py` (`published_revisions` and `_capture` expiry only), `src/cognia/cli/evidence.py`, `tests/kb_user/test_folder.py` (new) |
| Work | `DESIGN.md` §4; F1–F10 |
| Red tests | (1) `test_h5_one_command_adds_every_file_in_the_folder` — today `SystemExit(2)`. (2) A, B, A: A found, B not — today `SystemExit` 2. (3) `EvidenceWorkflow.publish_capture` patched to fail for one run, run again, each file found once. (3b) second run of an unchanged folder: the capture spy is never called; a removed file still on disk is dispatched and found again. (4) hidden, junction, hard link, empty, 1,048,577 bytes, CP949 bytes: `skipped` with the reason, none in `capture.sqlite`. (5) F10, `test_ingest_deadline_on_busy_pc`: real `main` with private `home` and seeded UTF-8 file. Drive the CLI and service clocks from one frozen clock. Advance to +50.7 s after request creation but before admission; today the single-file route returns `TIMEOUT` with API advice. It must succeed after F10. In a fresh case advance during capture to +121 s before the real publish lease claim; expect exit 1, retryable `TIMEOUT` and the exact PC message, then single-file same-key success at a fresh deadline. Cover the folder request and per-file text with the same parametrized test and confirm the normal rerun finds the file. No sleeps. |
| Controls | each skipped case has a plain sibling that is `added`; second run adds no generation; deleted file is `missing` and still found; single-file add gives the same data as before; only one of the two options → `INVALID_REQUEST`; each of the five stop messages gives `not_run` and exit 1 |
| Focused files | the owned test, `tests/cli/test_evidence.py` (guard, not edited), `tests/kb_user/test_start_messages.py`, `tests/cli/test_kb_read.py`, `tests/application/test_evidence.py`, `tests/application/test_source_remove.py` and `tests/application/test_storage_full.py` |
| Size | M (≤400) |
| Rollback | revert; added sources are ordinary sources |

After L4, the lead times one first ingest of 1,000 synthetic eligible files, with a 30-minute wall limit, and records elapsed time and files reached. Passing means all 1,000 are indexed within 30 minutes. Over the limit, L4 stays merged, README states the measured size reached instead of claiming the 1,000-file target, and add cost becomes its own work item before any 1,000-file claim. Report a run that cannot start as NOT_RUN with its blocker.

### README — lane L7: from zero to backup

| Item | Content |
|---|---|
| Owned | `tests/kb_user/test_readme.py` (L7, new); `README.md` (lead docs-only commit) |
| Work | `DESIGN.md` §6 outline; H3. Test and review the exact README candidate before merge. Integrate the tested check and the lead's docs-only README commit together after FOLDER and BACKUP finish |
| Red tests | `test_readme.py`: every `cognia` line in README ```bat blocks parses with the real parser, and the MCP JSON command/args parse, with all H3 outline items checked — today the backup and folder items are missing. A made-up bad line fails the check |
| Controls | `tests/kb_user/test_quickstart.py` passes unedited (not owned by this lane): the existing ```console block is unchanged; new commands stand in ```bat or ```json blocks, which it does not run |
| Focused files | `tests/kb_user/test_quickstart.py`, `tests/kb_user/test_readme.py` |
| Size | S |
| Rollback | revert the commit |

### HONEST — lane L6: help lists what works

| Item | Content |
|---|---|
| Owned | `src/cognia/cli/evidence.py`, `src/cognia/cli/product.py`, `tests/kb_user/test_help.py` (new) |
| Work | `DESIGN.md` §6; H1–H2 |
| Red tests | in `test_help.py`: every listed verb has help — today the usage choices list includes `doctor` without a help row. Running the printed `compile` route on a configured home gives `DENIED` |
| Controls | a parser built in the test with one extra helped verb and no sample makes the rule fail; hidden verbs still parse (`tests/cli/test_product.py` unchanged) |
| Verbs to sample | `init`, `doctor`, `reindex`, `ingest`, `job status`, `search`, `trace`, `read`, `context`, `capabilities`, `mcp`, `setup`, `backup`, `restore`, `rebind`, `remove` and `embed` (already merged). Configure the sample for the optional semantic route and retain the offline fake model; `mcp` is read-only |
| Focused files | the owned test, `tests/cli`, `tests/kb_user` |
| Size | S (≤150) |
| Rollback | revert |

## Audit 1225
The carried audit result predates this refresh. Its one High (moved folder stops capture) is confirmed on the host and is in L3. Medium and Low findings: `ANALYSIS.md` §8.

## Decisions carried forward

L3 refuses a backup source containing a link or junction. L4 skips non-UTF-8 inputs during the folder walk. One local binding per account changes only through explicit rebind. Local startup may name the configured folder or failing component, with the bounded, redacted format in DESIGN §2.

## Previous score closure

| Deduction | Closed by |
|---|---|
| 1. External backup connection | DESIGN §3 Copy method and Backup sequence snapshot to private storage first. PLAN L3 B12 checks the external destination and forbids a qualified open there. |
| 2. Scale timing | ANALYSIS §7 records first runs at 100, 300 and 1,000 plus the measured unchanged CPU cost and its provenance. PLAN after L4 supplies the current timed gate. |
| 3. Unchanged work | ANALYSIS §7 follows both preparations, receipts and lease/route work. DESIGN §4 separates current work from the proposed pin-and-hash skip. |
| 4. Permission wrapper | DESIGN §2 Where a refusal appears and PLAN L2 T4 give direct local advice and CLI evidence ownership. |
| 5. Absent databases | DESIGN §3 Copy method and Backup sequence omit absent databases. PLAN L3 red 9 verifies the never-ingested case and restore. |
| 6. Writable non-private destination | REQUIREMENTS B12 specifies backup and restore on a destination that the privacy check rejects. |
| 7. External destination control | PLAN L3 Controls include the non-private subtree, qualified-open spy, restore and cleanup. |
| 8. Scale gate threshold | PLAN after L4 requires all 1,000 within 30 minutes and defines the result if the limit is exceeded. |
| 9. README test order | PLAN L7 and DESIGN §6 require the executable parse check on the exact README candidate before merge. |
