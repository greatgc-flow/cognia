# Wave 1241 design: keep, reach and fill your data

Base: `dev` = `3eb5841`. Paths are under `cognia/src/cognia/` unless they start with `cognia/`, `tests/`, `_pkg/`. Requirement ids are from `REQUIREMENTS.md`, facts from `ANALYSIS.md`.

## 0. Command surface and common output

| Command | Lane | Purpose |
|---|---|---|
| `cognia kb setup <folder>` | ROOTS | make a private knowledge base and its config entry |
| `cognia kb ingest --root-id documents` | FOLDER | add every eligible file of the documents folder |
| `cognia kb backup <folder>` | BACKUP | copy the knowledge base into a new folder |
| `cognia kb restore <backup> <new folder>` | BACKUP | verify and copy back into an empty place |
| `cognia kb rebind [--documents <folder>] [--root <name>=<folder>]...` | BACKUP | make the `--data-root` folder the knowledge base of this Windows account |

The new commands print one JSON line: the `envelope.result` shape made by `cli/evidence.py` `_result`/`_failure`. Exit 0 on `OK`, 1 on `FAILED`. A bad argument prints the existing product `INVALID_REQUEST` envelope ("Invalid product request."), exit 1. No new error code.

| Code used | retryable | When |
|---|---|---|
| `INVALID_REQUEST` | false | destination not empty, not a set-up folder, unsafe manifest path, source cannot be backed up |
| `UNAVAILABLE` | true | another writer holds the claim; not configured (existing text) |
| `CONFLICT` | false | the knowledge base is bound to another folder |
| `PERMANENT_FAILURE` | false | damaged backup or an unclassified I/O failure |

BACKUP reuses `classified_storage_text` for all four merged storage outcomes, each retryable `UNAVAILABLE`. PLAN records the exact text and precedence.

## 1. CLAIM

Merged. The lab claims `lab2:` under `<data-root>/lab`. CLI capture uses the evidence authority and retains the narrow old-lab adoption rule.

## 2. ROOTS

### One folder diagnostic for the local operator

Add `application/private_folders.py`. `problem(folder, *, allow_missing=False) -> tuple[Path, str] | None` inspects the original absolute spelling before resolution. Walk components with direct `lstat` from the anchor, stop at the first link/junction or non-directory, and never descend through it. For an existing target, use `publish._private` through its module with the exact `_qualify_tree` boundary (target and parent strict, higher ancestors with `ancestor=True`). For a planned target, check the deepest existing prefix strictly as `namespace._provision` would when creating its first child; verify the final folders again after creation. A missing configured service root may be planned. A missing configured import root still goes through the config diagnostic below. Storage-classified exceptions propagate. Ordinary access errors identify the component with unreadable permissions. Storage qualification still runs at all mutation and use sites.

| What the probe sees | Reason in the message |
|---|---|
| Symbolic link or reparse point | `is a link or junction` |
| Existing non-directory | `is not a folder` |
| Required folder disappears after config load | `no longer exists` |
| `_private` returns false | `does not have verifiably private permissions` |
| Unclassified access/read error | `has permissions Cognia cannot read` |

Name the failing component. Render one message, `Folder "<display path>" <reason>. In cmd run: cognia kb setup "%USERPROFILE%\CogniaKB"`. Append `If that folder is already in use, choose another name under %USERPROFILE%.` Use `%USERPROFILE%` literally in the command. Substitute it for the actual profile prefix in a displayed path, apply the existing secret redactor, escape control characters and bound the displayed path at 120 characters with a leading `...` when truncated. Read no account/SID strings from ACLs. `FolderNotPrivate` carries the formatted advice separately from its internal `FOLDER_NOT_PRIVATE` code. It subclasses `PolicyConfigError` so startup catches can single it out.

### Where a refusal appears

Preserve declared folder spellings on the built-in `_LocalEvidenceConfig` (one defaulted, keyword-only tuple of `Path` values filled by `_entry`). Retain the canonical paths already used to select and operate the service. Add keyword-only `check_local_folders=False` to `application.evidence.open_evidence`. Keep its existing `load_local_config(data_root)` call and storage catch. When explicitly enabled, check the selected config's declared and canonical folders after loading, deduplicated. Check service first, then imports in config order. Compatible injected configs without declared paths use their canonical service/import fields. Validate the declared path before descending and keep all point-of-use checks. The default opener and `wiring.load_evidence_config` keep their programmatic call shape and treatment of native errors.

| Surface | Integration and exact result |
|---|---|
| Local evidence and product commands | `cli/evidence.open_evidence` opts in alongside `preserve_storage_faults=True`. Re-raise only the typed folder error before the existing `PolicyConfigError` catch. In `run` and `product.run`, render that exception as CKS `FAILED`, `UNAVAILABLE`, retryable true, no data/warnings, advice alone, exit 1 and empty stderr. Classify native probe errors with the existing CLI mapper before the generic product fallback. The exception route also covers `reindex`, `embed` and `remove`, whose unconfigured returns otherwise diverge. Envelope/argument validation keeps its current position. |
| `kb mcp` | Catch the typed error in `_serve_mcp` before the generic failure and before `anyio.run`. Print `error UNAVAILABLE: <advice>` on stderr, exit 1, no stdout or protocol initialization. Keep the merged native-storage branch and the existing actual-unconfigured message. |
| `web` / `serve`, service or lab folder | Keep `wiring.build_service` and `storage_error` intact. In the CLI's startup error handler, only for the real web command and a startup `STORAGE_UNAVAILABLE` with the existing generic private-storage message, probe the requested root and then an existing `lab` child. If the probe finds the refusal, print `error STORAGE_UNAVAILABLE: <advice>` on stderr and exit 1. If there is no folder diagnosis, or the diagnostic itself fails, preserve the original error. Never re-probe busy or classified startup errors. |
| `web` / `serve`, import folder | `_cmd_web` opts in before `open_lab_compare` and `serve`. On a typed refusal, close the already-built jobs store (releases its lab lock) and report `error STORAGE_UNAVAILABLE: <advice>` on local stderr. Route any classified fault from the new probe through `wiring.storage_error` and close the store; preserve the default app opener's existing behavior for a failed config read. A genuinely unconfigured web starts with no knowledge mount. |
| Requests of a running web or MCP process | The probe is absent from handlers. Keep the current authority, pin, redaction and generic refusal paths. |

### Entries whose import folders are gone (R8)

Use one scan in `application/evidence_config.py` for `provision` and `diagnose`, retaining their current public return and exception behavior. Keep `_entry` strict for direct callers. In the scan allow `_entry` to record missing imports only when strict resolution or the directory stat raises `FileNotFoundError`. Derive the absolute normalized path for containment using the existing resolver, and confirm the missing component by `lstat` along the original spelling, rejecting a symlink/junction or a non-directory in its existing prefix. Do not use `exists()` to infer absence. An access failure, device failure or a path that merely fails its type or shape check is never a disconnected folder.

Validate every field, all root IDs and all remaining import paths even for a missing entry, then apply duplicate service-root and given/resolved config-location checks against all declared roots, including the missing ones. If the matching entry has a missing import, refuse as before with `INVALID_CONFIG_TYPE: evidence.import_roots`. Otherwise exclude a missing entry from the selectable map. Preserve the current policy/semantic validation, storage exception propagation, syntax refusal, field-only diagnostics and byte contents. Setup uses the same scan to validate the entire candidate.

### `kb setup <folder>`

Add a product parser with one positional folder and dispatch it before constructing a CKS request. Import `application/kb_setup.py` lazily from `cli/product.run`. Keep layout and writing in the application module. It returns setup data or raises a typed refusal. The CLI formats the existing `cli.evidence._result/_failure` envelope.

1. Resolve the config choice with `service_config_path()`. If unset give `INVALID_REQUEST` and `Set COGNIA_SERVICE_CONFIG to the file to write.` Reject a setup target with parent traversal; convert relative paths to absolute paths before inspection. Check the layout target, existing children and proposed paths before changing the target. An absent or empty target qualifies. An interrupted setup may contain only empty `service` and/or `documents` before the marker exists. After a valid regular marker exists, allow existing contents only with both expected private child directories and the expected marker. Refuse a file, alias, unsafe ACL, unrelated nonempty target or invalid marker. Return nonretryable `INVALID_REQUEST` for a refused setup layout. Use `Choose a new folder.` for unrelated contents or parent traversal, the folder advice for a private-folder refusal (including an unsafe config location’s parent), and `The documents marker is invalid. Choose a new folder.` for a bad marker. No folder permissions are repaired.
2. Check config containment for the proposed service and documents paths before creating anything. Prepare the config parent with `namespace.prepare_data_root`; guard the read/validate/replace sequence with the existing qualified nonblocking directory lock helper `namespace._lock` and a config-specific sibling `.<name>.setup.lock`. When this lock is busy return retryable `UNAVAILABLE` with `Another Cognia command is updating this config. Retry when it has finished.` The lock may remain as an empty file. Use qualified, non-following reads for an existing config (plain, single-link, private file), reject config aliases (including aliases in the parent path), and keep the supplied and resolved locations for containment. Run the same syntax and policy parser as normal startup before changing the layout.
3. Make the base and two child directories with `prepare_data_root`. If absent, exclusively create `documents/.cognia-root` under the qualified, held import directory with bytes `b"cognia\n"`. On an existing marker, including a concurrent create, require a private, plain, single-link file and use the normal registered-root size check. Never replace the marker. Recheck target paths under the existing qualification before writing. A failed setup can leave the private layout/lock for a retry; it leaves existing documents and marker bytes alone.
4. Form one entry from the exact shipped defaults: `namespace="local"`, `actor="service-user"`, `scopes=["local"]`, `role="owner"`, `policy_epoch=1`, `policy="local-evidence"`, `profile="builtin-local"`, `root_id="documents"`, two layout paths and no semantic overrides. Quote absolute forward-slash paths as TOML basic strings with explicit Unicode-safe escaping. For a new file start with the shipped `service.example.toml` bytes and append the entry. For an existing file append after a separating newline, preserving the complete old byte prefix. If this service already has an entry, keep it byte-for-byte when it selects `local`, permits the default owner scope, and has the same `documents` root ID/path. Require the owner role and membership of `local` in the entry scopes. Keep its actor and other settings. If the existing entry is valid but incompatible, return `INVALID_REQUEST` with `This service_root already has different settings. Choose a new folder.`
5. Share the config writer with BACKUP via `write_entry(service_root, entry_toml, *, new_file_prefix=b"") -> bool`. Under the same config lock, use one internal read/validate/commit sequence for setup and this append API. An existing loadable selected entry is a no-write result. Setup also checks the selection rules in step 4 before returning. Validate the candidate with UTF-8 TOML, `parse_policy_slo_config`, the same given/resolved config location checks, and `provision` for the exact new root. Invalid settings give `INVALID_REQUEST` and `service.toml was not changed: <field-only diagnostic>`. Diagnose the parsed candidate through the shared scan, using the existing syntax, field, duplicate and containment messages. Do not print existing values. Write a unique, exclusive, qualified sibling temporary file, flush and fsync it, close it, then `os.replace` while holding the lock. Qualify the stage and recheck the destination before replace; clean only this operation's stage on failure. Preserve original bytes on refusal. Map classified storage failures with the merged helper and unclassified write failures to `PERMANENT_FAILURE`, `Could not write service.toml. The previous file was kept.`
6. Return `OK` with `service_root`, `documents`, `config`, `config_written` and `next`. `next` gives PowerShell `$env:COGNIA_HOME = '<service_root>'` (double embedded single quotes), tells the operator to save the text `Check the watermark.` as UTF-8 `notes.txt` under `documents`, then gives `cognia kb ingest --root-id documents --relative-path notes.txt --idempotency-key first` and `cognia kb search watermark`. Always include the conditional note `If this account already uses another knowledge base, switching to this one requires kb rebind (supplied by BACKUP).` A previous binding can outlive its config entry. No claim or rebind in setup. The operational steps work before FOLDER lands.

The exhaustive Win32 API fault matrix and combined receipt/binding faults stay with STORAGE follow-ups. They repeat covered error boundaries and add no new setup action for a PC user.

## 3. BACKUP

### Verbs
`cli/product.py`: remove the `backup`, `restore`, `relocate` parsers (`:53-59`), take them out of the `--revision` and idempotency loops and the `_payload` cases. The CKS operations in `contracts/` stay. Add `backup destination`, `restore source destination`, `rebind [--documents D] [--root name=D]` (`--root` repeatable). Logic: new `application/kb_backup.py`. `restore` and `rebind` need no configured data root: like `setup` they branch before `_dispatch`. `backup` needs the loaded config.

### Backup layout
```
<folder>/cognia-backup.json
<folder>/service/publication.sqlite, lease.sqlite3, evidence-receipts/...
<folder>/roots/<root_id>/...        every file of that import root
```
Manifest: `{"format": 1, "entry": {...}, "files": [{"path", "size", "sha256", "mtime_ns"}]}`. Paths use `/` and start with `service/` or `roots/<name>/`.

`entry` is every non-path field of the loaded config entry: `namespace`, `actor`, `scopes`, `role`, `policy_epoch`, `policy`, `profile`, `root_id`, `semantic_profile` and `semantic_floor` when set, and `root_names` (all import roots, also empty ones). No path is stored. The actor must survive: `job status` answers "not found" unless the receipt's actor equals the entry's (`application/evidence.py:963-982`). A root named `service` cannot be backed up (`INVALID_REQUEST`), because restore puts `service/` beside the root folders.

Excluded: `.backup-*`, `*-wal`, `*-shm`, `*-journal`, lock files, `.namespace.binding`, registry, `service.toml`, everything else in the service root (`lab/`, models, runtimes, jobs).

### Copy method

Make a private per-run `.backup-<hex>` snapshot folder under the service root with `prepare_data_root`. Keep the database names and connect-site inventory in `tests/storage/test_namespace.py:test_imp7_release_db_inventory`. For each existing mutable database, open the qualified source and the private snapshot using `publish._connect` and call `storage.backup.copy_sqlite_snapshot` (`:126-131`). Close both connections, then byte-copy and hash the snapshot into the external staging folder. The external destination never needs a qualified SQLite connection. Remove the per-run snapshot folder on success and failure. A genuinely absent database is omitted and restore accepts its absence; other probe/open failures follow the normal failure mapping. Projection SQLite files are immutable artifacts and are copied byte-for-byte.

### Backup sequence
1. Load the config of `--data-root` through the ROOTS local opener so ACL advice and classified faults reach the console; unconfigured → the existing envelope.
2. Destination: absent or an empty folder, parent exists, not inside a source root. Otherwise `INVALID_REQUEST`.
3. Claim: `open_namespace(config.identity.namespace, authorities=[(config.identity.namespace, service/"publication.sqlite")], import_roots=config.registered_roots)`. The claim can create the service authority on an unused setup. The import databases and lease DB remain optional. Busy → `UNAVAILABLE` `BUSY_TEXT`. Held until step 6 ends. Readers (web, MCP) keep working; they do not write.
4. A link, junction or hard-linked file in a source → `INVALID_REQUEST` "Backup refused: <relative path> is a link. Nothing was written."
5. Copy into `<destination>.partial-<hex>`, made with plain `mkdir`: databases through the snapshot folder, the rest directly, hashing while reading; reread each copy and compare. Remove only this run's snapshot folder, also on error. A database that does not exist yet is left out; restore accepts its absence.
6. Write the manifest last. If the destination exists, `os.rmdir` it (Windows cannot rename onto a folder; `rmdir` fails on a folder that is no longer empty → `INVALID_REQUEST`, nothing lost), then rename. Any error removes the partial folder.

`data` = `{"backup", "files", "bytes", "contains"}` with `contains` = "Your documents and every captured version, also removed ones still in history. Not encrypted: anyone who can read this folder can read them."

The destination need not be private (an external drive often cannot be). Hashes show damage, not who wrote the files; restore only from a backup you keep.

### Restore sequence
1. Read the manifest. Refuse before any write: unknown format; a path that is absolute, has a drive, `..`, `\`, an empty part, or an unknown prefix; a `root_id` that is not a plain folder name.
2. Every listed file exists, is a plain file, has the listed size and hash; no unlisted file. Otherwise `PERMANENT_FAILURE` "Backup is damaged: <path>."
3. Destination absent or an empty folder. `problem()` on its parent → the ROOTS advice.
4. Build `<destination>.restoring-<hex>` with `prepare_data_root`: `service/` and one folder per name in `entry.root_names`. Copy, rehash every copy, set `mtime_ns` from the manifest (so `lexical_stat`, written at `storage/publish.py:639`, still matches and search need not rehash, `:703-719`). Then write `service/kb-entry.json` = the manifest's `entry`.
5. `os.rmdir` an existing empty destination, then rename. Any error removes the temporary folder.

It changes no registry file and no config. `data` = `{"service_root", "documents", "next": ["set COGNIA_HOME=<service_root>", "cognia kb rebind"]}`.

### Rebind
`storage/namespace.py` gets `rebind_namespace(namespace, authority_path) -> bool` (changed or already bound):
locks on the folder and on `<registry>/<key>.lock` (busy → `NamespaceBusy`), `.claims.lock`, `_check_authority_namespace`, no other non-lab entry names the location; then forward, then reverse, using the merged `namespace._record` stage and checks. A crash between them is repaired by running it again. It does not require the old reverse file to match.

If `<service_root>/lab` exists, `kb rebind` also calls it for `"lab2:" + normcase(service_root)` on `lab/publication.sqlite`. A moved or copied folder carries `lab/.namespace.binding` for its old path, so without this the web page would stay refused. Before the rebind, `web` on such a folder shows its existing storage message.

`kb rebind` uses `--data-root` as the service root. **Settings**, first that applies:

1. the loadable entry of this root (kept; no config write);
2. `<service_root>/kb-entry.json` (restored folder); it is checked by `_entry` like a config entry;
3. (moved, no backup) the config entry whose `<service_root>/publication.sqlite` hashes to the registry's current forward record for `local`, read with the new `namespace.bound_digest(namespace)` **before** rebinding;
4. the `kb setup` defaults.

If an entry names this root but an import folder of it is gone → `INVALID_REQUEST` "service.toml names a missing folder for this knowledge base: <path>. Put it back or edit that line."

**Folders** (cases 2-4): for each name in `root_names`, `--root name=D`; `--documents D` is the same for `root_id`; else `<parent>/<name>`. `root_id`'s folder must hold `.cognia-root`. A missing folder → `INVALID_REQUEST` "Name the folder with --root <name>=<folder>."

Order: `problem()` on all folders → write the entry with the ROOTS writer (if it cannot load, nothing changes) → `rebind_namespace` → delete `kb-entry.json`. Run again after a crash, case 1 applies and the binding is completed. `data` = `{"service_root", "rebound": bool, "config_written": bool}`.

### Old place (B9) and moved folders
`namespace.py`: a forward record naming another location raises `NamespaceMoved(NotFound)` instead of plain `NotFound`. `facade.py` catches it before `NotFound` → `CONFLICT` "This folder is not the current knowledge base of this account (it was moved or restored). To use this folder, run: cognia kb rebind". This answers the old folder after a rebind, and a moved or restored folder before one. `web` and `lab2` claims do not raise it (the name is derived from the folder, so the reverse file fails, not the forward record).

Move = move the folder, set `COGNIA_HOME` to the new service folder, `kb rebind` (with `--documents`/`--root` if a folder is not beside `service`). The old entry stays in `service.toml`, skipped while its folders are gone.

### Failure cases

| Case | Result |
|---|---|
| power cut during backup or restore | the per-run stage can remain under its temporary name, including a private snapshot stage after a killed backup. The final name is used only on commit |
| disk full | temporary folder removed; retryable `UNAVAILABLE` + `STORAGE_FULL_TEXT` (§0) |
| backup of a moved, not rebound folder | the claim raises `NamespaceMoved` → the same `CONFLICT` |
| two entries share `local` on one account | one is current; `kb rebind` switches |

## 4. FOLDER

### Command
In `cli/evidence.py:30-37`, `--relative-path` and `--idempotency-key` stop being `required`; their help strings stay. Both given → today's path, unchanged. Exactly one → `INVALID_REQUEST` "Give both --relative-path and --idempotency-key, or neither." Neither → folder run. Logic: new `application/kb_folder.py`; `cli/evidence.py` builds one capture request per file as `_reindex` does (`:215-223`), key `folder:{request_id}-{n}`.

### Selection
The walk uses `os.scandir`, never follows a link, sorts by path.

| Item | Outcome |
|---|---|
| top-level `.cognia-root`, `capture.sqlite*`, `publication.sqlite*`, `projections/`, `.namespace.*`, `.capture-import` | state: not listed |
| dot name or Windows hidden attribute | `skipped` `hidden`; a hidden folder is listed once and not entered |
| symlink or junction | `skipped` `link` |
| link count other than 1 | `skipped` `hard_link` |
| 0 bytes | `skipped` `empty` |
| over 1,048,576 bytes | `skipped` `too_large` |
| not strict UTF-8 | `skipped` `not_utf8` (UTF-16 and CP949 included) |
| `refusal.spell` refuses the path | `skipped` `name` |
| anything else | eligible |

No extension list: any UTF-8 text is taken, as by the single-file command.

### Sequence
1. Facade configured? If not, the existing envelope. `qualify_import_root` refusal (no marker) → its existing text, nothing walked.
2. Read `{source_id: latest revision}` and `{origin_key}` for this namespace and `root_id` from `capture.sqlite` (`source`, `source_version`) with `evidence._existing_database`. No database → empty.
3. **Skip what is already searchable.** Read and hash each eligible file once. It is `unchanged`, with no dispatch, when both hold: the hash equals the `raw_hash` of its latest revision, and that revision is published and not hidden in the current evidence generation. The second fact comes from a new read-only `LocalEvidence.published_revisions(refs)` beside `legacy_paths` (same `current` → `pin` pattern, `Publisher.published_in` and `hidden`; the pin is taken again if it lapses). If it cannot be read, every file is dispatched.
4. Dispatch the others: new, changed, removed, and those a killed run captured but did not publish. Status from the returned `source_ref`: id not known → `added`; revision above the known one → `updated`; else `unchanged`. A to B to A gives revision 3, so `updated`.

A new index format does not make a file "changed": `kb reindex` upgrades it, as today. The single-file command still always dispatches.
5. Captured paths with no file on disk → `missing`. Nothing is removed; hits stay.

`data` = `{"files": [{"path", "status", "reason"?}], "counts": {"added","updated","unchanged","skipped","failed","missing","not_run"}}`, envelope `OK`. `reason` for `failed` is the error code. Exit 1 if `failed` or `not_run` is above 0.

### Failure cases
- A result whose `safe_message` matches `BUSY_TEXT` or any of the four merged STORAGE texts in PLAN stops the run. That file and all later ones are `not_run`. Preserve the whole-command classified failure if a required pre-walk or inventory read fails; retain the existing dispatch fallback for a normal pin lapse.
- Any other failure marks the file `failed` and the run goes on.
- A file that changes between the walk and the capture is read again by capture; its own refusal applies.
- Power cut: run again. Captured and published files are `unchanged` and are not dispatched; captured, unpublished ones are published and also read `unchanged`; the rest are `added`. Keys are new per run, so no `CONFLICT`.
- A file removed with the merged `kb remove` and still on disk is added again. A removed file no longer on disk is listed `missing`. The README says both.

### Capture deadline (F10)

For interactive `ingest` only, build both the single-file and each folder capture request with a 120,000 ms deadline. Reuse `_request` with an explicit capture limit and an explicit `_deadline` ceiling so the existing 30,000 ms clamp stays in force for other callers, including reindex. Start the per-file clock when building that file's request. Keep query SLO caps. On capture expiry, map `TIMEOUT` locally to `The PC is busy. Run the same command again.` and keep retryable true. A single-file result stays `FAILED`. Folder records that file as `failed` with `reason: "TIMEOUT"` and its retryable error, then continues; exit 1.

Inside `LocalEvidence._capture`, translate the explicit lease `ValueError("DEADLINE")`, an expired `IncompleteReceipt`, or an unswapped publication with `reason` of `lease` or `cas` and an expired request clock to `TimeoutError("TIMEOUT")`. Keep refusal precedence, preserve valid already-completed results, and never relabel classified storage errors. The facade and remote clock guidance stay in use. No automatic retries or changes to capture identity, lease fencing or publication order.

### Publications and cost
Count one publication per file that is new, changed, previously removed but still present, or left unpublished by an interrupted run. Unchanged files cost a read and a hash each; no receipt row. Cost: `ANALYSIS.md` §7.

## 5. MEASURE

Merged. The opt-in run and normal reopen control live in `tests/kb_user/test_measure.py`.

## 6. HONEST
- In `cli/product.py` and `cli/evidence.py`, every working verb gets `help=`. `compile`, `proposal`, `approve`, `wiki`, `correct`, `audit` stay parseable (they answer `DENIED` as today) and get no help.
- At the end of `evidence.register`: `commands.metavar = "{" + ",".join(a.dest for a in commands._choices_actions) + "}"`, so `--help` lists exactly the verbs that have help. `product.register` runs first (`add_subparsers`), so both groups are covered.
- `tests/kb_user/test_help.py` reads the listed names from the parser, holds one sample command per name, fails on a missing sample, and runs each on a configured home; none may answer `DENIED` or `UNSUPPORTED_CAPABILITY`. `mcp` runs as a child with `stdin=DEVNULL`.

### README outline (lane L7, after FOLDER and BACKUP, before HONEST)
`tests/kb_user/test_quickstart.py` runs every `cognia` line of every ```console block, needs the first two to be `kb ingest` and `kb search` with one hit, every one to be a `kb` command printing a JSON success, and reads the first two console lines as the example folders. So the existing ```console block stays unchanged (titled "Manual setup, one file") and the test is not edited. All new commands (`kb setup`, the folder add, `web`, the MCP entry, backup, restore, rebind, move) go in ```bat or ```json blocks, which it does not run. README lane L7 adds the parser check before its merge, including the MCP JSON args. HONEST consumes the checked README.
1. Install. 2. `kb setup`, `set COGNIA_HOME`. 3. Put files in `documents`; `kb ingest --root-id documents`; what is skipped. 4. `kb search`. 5. `cognia web` (same data root). 6. Agent: MCP client entry `"command": "cognia", "args": ["--data-root", "<service_root>", "kb", "mcp"]`, read-only. 7. Backup, restore, rebind, move; what a backup holds. 8. Upgrade from the earlier layout (automatic) and no downgrade of the web page. 9. Document optional search by meaning with a configured and pinned model (`kb embed`, `kb search --mode meaning`), and merged `kb remove`. PDF/Office, UTF-16/CP949 search, scheduled backup and a background service remain outside the feature set. Backups are unencrypted. One knowledge base per Windows account can hold the active `local` binding at a time.

## 7. Worked example (cmd, invented files)

This is also the walk through the whole user path after the last lane. Every folder is new and disposable; never use a folder that holds real documents, and delete nothing during the walk.

The binding of the knowledge base belongs to the Windows profile (`Path.home()/.cognia/namespaces`, from `USERPROFILE`), and the config to `%LOCALAPPDATA%\cognia`. A walk in the normal profile would take the binding away from a knowledge base in use. So each walk gets its own profile folder and its own config file, set before the first `cognia` command and only in this cmd window. Start every program of the walk from this window, also the web page and the MCP client.

First choose the number and check that nothing is there:
```
set TRIAL=%LOCALAPPDATA%\cognia-tests\walk-1
if exist "%TRIAL%" echo TAKEN
if exist "%TRIAL%-backup" echo TAKEN
```
If `TAKEN` is printed, take another number and check again. Only when nothing is printed:
```
mkdir "%TRIAL%\profile"
set USERPROFILE=%TRIAL%\profile
set COGNIA_SERVICE_CONFIG=%TRIAL%\profile\service.toml
python -c "import pathlib; print(pathlib.Path.home())"
```
The last line must print `%TRIAL%\profile`; otherwise stop. Note the file times of `.cognia` in the normal profile now; they must be the same after the walk.

```
cognia kb setup "%TRIAL%\KB"
set COGNIA_HOME=%TRIAL%\KB\service
```
In `%TRIAL%\KB\documents` save as UTF-8:
- `회의 자료\주간.txt`: `다음 점검 때 watermark 값을 다시 확인한다`
- `notes\plan.txt`: `Review the watermark before Friday.`
- `notes\.draft.txt` (any text)

```
cognia kb ingest --root-id documents
```
→ counts `added 2, skipped 1` (`.draft.txt`, `hidden`). Now the binding exists: `%TRIAL%\profile\.cognia\namespaces` holds a `.binding` file (the first write creates it, `kb setup` does not). If it is not there, stop: the walk is writing to another profile.
```
cognia kb search watermark --mode fts
```
→ 2 hits. `cognia web` and the `kb_search` tool of `cognia kb mcp` show the same two.
```
cognia kb ingest --root-id documents
```
→ `unchanged 2, skipped 1`, no new generation.
```
cognia kb backup "%TRIAL%-backup"
cognia kb restore "%TRIAL%-backup" "%TRIAL%\KB2"
set COGNIA_HOME=%TRIAL%\KB2\service
cognia kb rebind
cognia kb search watermark --mode fts
```
→ the same 2 hits; `config_written: true`. Save `notes\new.txt`, run the folder add → `added 1`. In the old folder the same add now answers `CONFLICT` naming `kb rebind`.

Move (rename `KB2` to `KB3`, set `COGNIA_HOME`, `kb rebind`): the forward record names `KB2\service`, so that entry's actor, scopes and semantic settings are copied into the new entry.

Original lost: a second walk in a new cmd window with a new number, so with its own profile folder and config, up to and including the backup. Then rename `KB` to `KB-lost` (a rename stands for the loss), restore to `KB2` and rebind as above: the old entry's import folder is gone and its service root is another one, so it is skipped and the new entry loads; the search gives the same 2 hits.

| Pass | Expected |
|---|---|
| Same evidence everywhere | CLI, web page and MCP name the same two files and lines |
| Nothing changed, nothing written | second folder add: `unchanged 2`, the generation number is the same as before |
| Restore, move and loss | after each rebind the search gives the same two hits |
| Backup on an external drive | one more backup **to** a new folder on such a drive, then a restore **from** it to a new folder under `%TRIAL%` (the destination of a restore must be private, a drive often is not), rebind, the same two hits. No drive attached: `NOT_RUN` |

Raw output goes to `_pkg/plan/results/`, the figures to `docs/MEASUREMENTS.md`. The trial folders are removed afterwards by the person or agent that made them, after a look at what is in them.

## 8. Rejected options

- Let the lab and `local` share one namespace: lab writes would block every capture.
- Delete old `lab:` registry entries: unnecessary, and deletion of binding state is not reversible.
- Let ROOTS fix the ACL: the rule says never change an existing folder.
- A new `kb doctor` check only: people meet the refusal at first use, not in `doctor`.
- A global privacy preflight on every config read would change programmatic open and remote bootstrap behavior. Check the selected entry only at local CLI/web/MCP startup.
- Zip archive for backup: a folder can be checked file by file and needs no new code path.
- Back up with `storage/portable.py`/`snapshot.py`: they assume one authority folder.
- Rebind automatically when the old folder is gone: a detached drive looks the same as a moved folder.
- Folder add in one publication: would change the publication transaction and retry boundaries.
- Skip unchanged files on the hash alone: a file that a killed run captured would stay unpublished, so the skip also asks the published generation.
- Dispatch every unchanged file: the whole pipeline runs before it answers "current", 0.23 CPU s per file (`ANALYSIS.md` §7).
- A hand-kept list of working verbs: the brief forbids it.
- Let the writer delete or replace entries of missing folders: it rewrites the user's TOML, and a detached drive would lose its entry.
- Keep settings only in `service.toml`: it is not in the backup and may be lost with the machine.
- Change `test_quickstart.py` to run the new commands: restore and rebind need two machines' worth of state; the lanes' own tests run them.
