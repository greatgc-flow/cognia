# Wave 1241 design: keep, reach and fill your data

Base: `dev` = `aa94708`. Paths are under `cognia/src/cognia/` unless they start with `cognia/`, `tests/`, `_pkg/`. Requirement ids are from `REQUIREMENTS.md`, facts from `ANALYSIS.md`.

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
| `PERMANENT_FAILURE` | false | damaged backup, or an I/O failure other than a full disk |

A full disk or other storage fault follows wave 1243 (`_pkg/plan/wave-1243/PLAN.md` D5): once its lane ANSWERS is merged, the backup commands answer `UNAVAILABLE` with its `STORAGE_TEXT`.

## 1. CLAIM

### Data
- The lab (web, `jobs`) authority moves to `<root>/lab/publication.sqlite` under namespace `"lab2:" + normcase(root)`. `BlobStore(root)` is unchanged, so models, runtimes and jobs do not move.
- The data root is no longer locked or bound by the lab. The CLI keeps namespace `local` on `<root>/publication.sqlite`.
- A new name (`lab2:`) is needed because the old forward record of `lab:<root>` names the old location and would refuse the new one.

### Sequence: `build_service` (`wiring.py:664-692`)
`prepare_data_root(root)` → `prepare_data_root(root/"lab")` → `open_namespace("lab2:…", authorities=[(name, root/"lab"/"publication.sqlite")], import_roots={})`. Error mapping is unchanged.

### Sequence: adoption in `_claim` (`namespace.py:177-202`)
Applies only when the namespace does not start with `lab:` or `lab2:`. Let `old = "lab:" + normcase(str(path.parent))`.
1. After the two locks, if `<folder>/.namespace.binding` holds `sha256(old)`, treat it as absent.
2. Run today's checks (authority rows, registry scan). The scan skips exactly one entry, `sha256(old) + ".binding"`.
3. Record the forward binding, then replace the reverse file: write a temporary file with `_record`, then `os.replace`.

No registry file is deleted. A crash between the steps leaves the old reverse file; the next run repeats the adoption.

### Upgrade cases

| Today's order | State | After this lane |
|---|---|---|
| CLI first (web refused) | reverse = `local` | web starts and claims `lab/`; nothing is rewritten |
| Web first (CLI says "Not found.") | reverse = `lab:<root>`, no `local` rows | first `kb ingest` adopts; web claims `lab/` |
| Web first, new web started before any CLI use | the same | web uses `lab/`; the later `kb ingest` adopts |

Downgrade: an old web refuses an adopted folder (its `lab:` claim meets `local`). The README says this.

### Busy (C5)
`facade.py` gets `BUSY_TEXT = "The knowledge base is busy (another cognia command is writing). Retry when it has finished."` and, **before** `except NotFound` (`:148`), `except NamespaceBusy:` → `_failure(request, "UNAVAILABLE", BUSY_TEXT)`.

### Failure cases

| Case | Result |
|---|---|
| second `web`/`jobs` on one root | `NamespaceBusy` on `lab/` → the existing `BUSY` message, exit 1 |
| old web still running, new `kb ingest` | it holds `<root>/.namespace.lock` → `UNAVAILABLE` busy text |
| reverse holds any other digest, or another non-lab entry names the location | refused as today (C7) |

## 2. ROOTS

### The check: new `application/private_folders.py`
`problem(folders) -> tuple[Path, str] | None`. It calls `publish._private` through the module (test patches keep working) with the same walk as `publish._qualify_tree` (`publish.py:483-495`): the folder and its parent strictly, every higher folder with the ancestor rule. For a folder that does not exist yet, it starts at the deepest existing parent. It reads only.

| Reason text | Condition |
|---|---|
| `is a link or junction` | reparse point or symlink anywhere on the path |
| `is owned by or writable by another account` | `_private` returns not `True` |
| `has permissions that cannot be read` | `OSError` |

`advice(folder, reason) -> str` returns `<folder> <reason>; in cmd run: cognia kb setup "%USERPROFILE%\CogniaKB"`. `%USERPROFILE%` stays literal. A folder longer than 120 characters is shown as `...` plus its last 117. No account name or SID is ever read into a message.

The suggested folder is under the user profile because the parent must pass the strict rule; a new folder beside a drive-root folder would fail again.

### Where a refusal appears

| Surface | Hook | What it shows |
|---|---|---|
| `kb` evidence and product commands | `wiring.load_evidence_config`: after `provision` returns a config, check `service_root` and every import root; raise `PolicyConfigError("FOLDER_NOT_PRIVATE", advice)` | `UNAVAILABLE`, `safe_message` = the advice alone, exit 1. `cli/evidence.py` `open_evidence` catches every `PolicyConfigError` as "not configured"; for `exc.code == "FOLDER_NOT_PRIVATE"` the facade carries the advice instead, because the settings are fine and the setup text would mislead |
| `kb mcp` start | same hook, through `_serve_mcp` | stderr of the local start command, exit 1; no MCP message is sent |
| `web`, data root | `build_service`: in the `prepare_data_root` `except`, if `problem([requested])`, raise `LabError` `STORAGE_UNAVAILABLE` with `message=advice` | local stderr, exit 1 |
| `web`, import root | `_cmd_web` → `open_evidence` raises; `main.py:249-260` prints it, with action `Run the command above, then set COGNIA_HOME as it prints.` | local stderr, exit 1; no server starts |
| a running web or MCP server whose folder is opened later | no change | generic answers as today, no path |

The check runs on every config that loads, so config-parsing tests that use `tmp_path` (not private on Windows) patch `private_folders.problem`; `PLAN.md` L2 lists them.

So a path reaches only the console of the person who started the program. The existing `_UnconfiguredFacade` already prints the data root there.

With the 120-character folder limit the message stays far within the 2048 characters of `safe_message`; a test uses long paths.

### Entries whose folders are gone (`application/evidence_config.py`, R8)
Today `_entry` needs every import root to exist (`:176`) and `provision` returns `None` when any entry raises (`:244-253`), so a moved or deleted knowledge base disables every other one, and also a candidate file that only appends a new entry.

New rule, in `provision` and `diagnose`, before `_entry`: **skip** an entry when both hold: its `service_root` resolves to another folder than the requested data root, and one of its `import_roots` paths does not exist (`os.stat` raises `FileNotFoundError`; any other error is not "gone"). Every other entry is checked as today, the duplicate and protected-location rules apply to what is loaded, and the requested root's own entry is never skipped. Nothing in the file is removed or rewritten: a detached drive comes back with its entry intact.

### `kb setup <folder>`: new `application/kb_setup.py`, registered in `cli/product.py`
`register` adds `setup` with `product_command=True`; `run` branches on the operation before `_dispatch` and imports the module lazily (keeps `tests/cli/test_evidence.py:493-525` green).

Sequence:
1. Config location = `service_config_path()`. None → `INVALID_REQUEST` "Set COGNIA_SERVICE_CONFIG to the file to write."
2. The folder must be absent, empty, or already hold `service/` and `documents/.cognia-root`. Otherwise `INVALID_REQUEST` "Choose a new folder."
3. `problem()` on the folder → `INVALID_REQUEST` with the advice. Nothing is created.
4. Create with `storage.namespace.prepare_data_root`: folder, `service`, `documents`. It creates with mode 0o700 and verifies; it never changes an existing ACL. Write `.cognia-root` = `cognia\n` if absent.
5. Config. Absent: the text of `application/service.example.toml` plus one filled `[[evidence]]` entry (values of the commented block, paths written with `json.dumps`, `/` separators). Present with this `service_root`: no write. Present otherwise: old bytes + appended entry.
6. Before writing, the candidate must load: `tomllib`, `parse_policy_slo_config`, `provision` returns this root (gone entries skipped, R8), config outside all data roots. Any failure → `INVALID_REQUEST` "service.toml was not changed: <code and field>", old bytes kept.
7. Write to a temporary sibling, then `os.replace`.

`data` = `{"service_root", "documents", "config", "config_written": bool, "next": [...]}`. `next` = `set COGNIA_HOME=<service_root>`, `put UTF-8 text files into <documents>`, `cognia kb ingest --root-id documents`, and, when the config already had another entry: `if you used another knowledge base before: cognia kb rebind`.

Until FOLDER merges, the third step fails on argument parsing; until BACKUP merges, `rebind` does not exist. The README lands after both.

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

`entry` is every non-path field of the loaded config entry: `namespace`, `actor`, `scopes`, `role`, `policy_epoch`, `policy`, `profile`, `root_id`, `semantic_profile` and `semantic_floor` when set, and `root_names` (all import roots, also empty ones). No path is stored. The actor must survive: `job status` answers "not found" unless the receipt's actor equals the entry's (`application/evidence.py:581-585`). A root named `service` cannot be backed up (`INVALID_REQUEST`), because restore puts `service/` beside the root folders.

Excluded: `.backup-*`, `*-wal`, `*-shm`, `*-journal`, lock files, `.namespace.binding`, registry, `service.toml`, everything else in the service root (`lab/`, models, runtimes, jobs).

Copy method: `capture.sqlite`, both `publication.sqlite` files and `lease.sqlite3` with `storage.backup.copy_sqlite_snapshot` over connections from `publish._connect` (no new connect site, no new database name, so `tests/storage/test_namespace.py:658-741` stays true). `_connect` refuses a folder that is not private, and the destination may be such a folder, so a snapshot is first written to `<service root>/.backup-<hex>/` (made with `prepare_data_root`) and then copied to the destination as bytes, one database at a time. Everything else, including everything under `projections/`, byte for byte.

### Backup sequence
1. Load the config of `--data-root` (`evidence_config.load`); unconfigured → the existing envelope.
2. Destination: absent or an empty folder, parent exists, not inside a source root. Otherwise `INVALID_REQUEST`.
3. Claim: `open_namespace("local", authorities=[("local", service/"publication.sqlite")], import_roots=config.registered_roots)`. Busy → `UNAVAILABLE` `BUSY_TEXT`. Held until step 6 ends. Readers (web, MCP) keep working; they do not write.
4. A link, junction or hard-linked file in a source → `INVALID_REQUEST` "Backup refused: <relative path> is a link. Nothing was written."
5. Remove any `.backup-*` folder that a killed backup left in the service root (the claim is held, so no other backup uses it). Copy into `<destination>.partial-<hex>`, made with plain `mkdir`: databases through the snapshot folder, the rest directly, hashing while reading; reread each copy and compare. Remove the snapshot folder, also on error. A database that does not exist yet is left out; restore accepts its absence.
6. Write the manifest last. If the destination exists, `os.rmdir` it (Windows cannot rename onto a folder; `rmdir` fails on a folder that is no longer empty → `INVALID_REQUEST`, nothing lost), then rename. Any error removes the partial folder.

`data` = `{"backup", "files", "bytes", "contains"}` with `contains` = "Your documents and every captured version, also removed ones still in history. Not encrypted: anyone who can read this folder can read them."

The destination need not be private (an external drive often cannot be). Hashes show damage, not who wrote the files; restore only from a backup you keep.

### Restore sequence
1. Read the manifest. Refuse before any write: unknown format; a path that is absolute, has a drive, `..`, `\`, an empty part, or an unknown prefix; a `root_id` that is not a plain folder name.
2. Every listed file exists, is a plain file, has the listed size and hash; no unlisted file. Otherwise `PERMANENT_FAILURE` "Backup is damaged: <path>."
3. Destination absent or an empty folder. `problem()` on its parent → the ROOTS advice.
4. Build `<destination>.restoring-<hex>` with `prepare_data_root`: `service/` and one folder per name in `entry.root_names`. Copy, rehash every copy, set `mtime_ns` from the manifest (so `lexical_stat`, written at `publish.py:619`, still matches and search need not rehash, `:677-690`). Then write `service/kb-entry.json` = the manifest's `entry`.
5. `os.rmdir` an existing empty destination, then rename. Any error removes the temporary folder.

It changes no registry file and no config. `data` = `{"service_root", "documents", "next": ["set COGNIA_HOME=<service_root>", "cognia kb rebind"]}`.

### Rebind
`storage/namespace.py` gets `rebind_namespace(namespace, authority_path) -> bool` (changed or already bound):
locks on the folder and on `<registry>/<key>.lock` (busy → `NamespaceBusy`), `.claims.lock`, `_check_authority_namespace`, no other non-lab entry names the location; then forward, then reverse, each temp + `os.replace`. A crash between them is repaired by running it again. It does not require the old reverse file to match.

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
| power cut during backup or restore | only a `.partial-`/`.restoring-` folder; never the destination name |
| disk full | temporary folder removed; `PERMANENT_FAILURE`, after ANSWERS `UNAVAILABLE` + `STORAGE_TEXT` (§0) |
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
- A result whose `safe_message` is `BUSY_TEXT`, or wave 1243's `STORAGE_TEXT` (D5), stops the run: that file and all later ones are `not_run`.
- Any other failure marks the file `failed` and the run goes on.
- A file that changes between the walk and the capture is read again by capture; its own refusal applies.
- Power cut: run again. Captured and published files are `unchanged` and are not dispatched; captured, unpublished ones are published and also read `unchanged`; the rest are `added`. Keys are new per run, so no `CONFLICT`.
- A file removed with the planned `kb remove` and still on disk is added again. A removed file no longer on disk is listed `missing`. The README says both.

### Publications and cost
Publications per run = new files + changed files + files a killed run left unpublished. Unchanged files cost a read and a hash each; no receipt row. Cost: `ANALYSIS.md` §7.

## 5. MEASURE
`tests/kb_user/test_measure.py`, using the `home` fixture and `cognia.cli.main.main` with single-file adds (so it does not wait for FOLDER).
- `test_measure` skips unless `COGNIA_MEASURE=1`. `COGNIA_MEASURE_SIZES` (default `100,300,1000`), `COGNIA_MEASURE_LIMIT` seconds (default 900).
- Invented text, 60 lines per file. Per size one line: `MEASURE commit=<sha> n=<N> add_s=<> add_cpu_s=<> again_s=<> search_s=<> mb=<>`. At the limit: `MEASURE reached n=<k> limit_s=<>` and pass.
- `test_reopen_keeps_hits` runs in the normal suite (M4): add, search, open a new facade, same hits.

## 6. HONEST
- In `cli/product.py` and `cli/evidence.py`, every working verb gets `help=`. `compile`, `proposal`, `approve`, `wiki`, `correct`, `audit` stay parseable (they answer `DENIED` as today) and get no help.
- At the end of `evidence.register`: `commands.metavar = "{" + ",".join(a.dest for a in commands._choices_actions) + "}"`, so `--help` lists exactly the verbs that have help. `product.register` runs first (`add_subparsers`), so both groups are covered.
- `tests/kb_user/test_help.py` reads the listed names from the parser, holds one sample command per name, fails on a missing sample, and runs each on a configured home; none may answer `DENIED` or `UNSUPPORTED_CAPABILITY`. `mcp` runs as a child with `stdin=DEVNULL`.

### README outline (lane L7, after FOLDER and BACKUP, before HONEST)
`tests/kb_user/test_quickstart.py` runs every `cognia` line of every ```console block, needs the first two to be `kb ingest` and `kb search` with one hit, every one to be a `kb` command printing a JSON success, and reads the first two console lines as the example folders. So the existing ```console block stays unchanged (titled "Manual setup, one file") and the test is not edited. All new commands (`kb setup`, the folder add, `web`, the MCP entry, backup, restore, rebind, move) go in ```bat or ```json blocks, which it does not run. HONEST parses every `cognia` line of the ```bat blocks with the real parser, so a wrong verb or option fails.
1. Install. 2. `kb setup`, `set COGNIA_HOME`. 3. Put files in `documents`; `kb ingest --root-id documents`; what is skipped. 4. `kb search`. 5. `cognia web` (same data root). 6. Agent: MCP client entry `"command": "cognia", "args": ["--data-root", "<service_root>", "kb", "mcp"]`, read-only. 7. Backup, restore, rebind, move; what a backup holds. 8. Upgrade from the earlier layout (automatic) and no downgrade of the web page. 9. Not built: embeddings, PDF/Office, UTF-16/CP949 search, automatic or scheduled backup, **no encryption**, no background service, one knowledge base per Windows account at a time.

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
- Preflight in `cli/evidence.py`: shared with open lanes; the config loader covers the same commands.
- Zip archive for backup: a folder can be checked file by file and needs no new code path.
- Back up with `storage/portable.py`/`snapshot.py`: they assume one authority folder.
- Rebind automatically when the old folder is gone: a detached drive looks the same as a moved folder.
- Folder add in one publication: needs `publish.py`, which open lanes own.
- Skip unchanged files on the hash alone: a file that a killed run captured would stay unpublished, so the skip also asks the published generation.
- Dispatch every unchanged file: the whole pipeline runs before it answers "current", 0.23 CPU s per file (`ANALYSIS.md` §7).
- A hand-kept list of working verbs: the brief forbids it.
- Let the writer delete or replace entries of missing folders: it rewrites the user's TOML, and a detached drive would lose its entry.
- Keep settings only in `service.toml`: it is not in the backup and may be lost with the machine.
- Change `test_quickstart.py` to run the new commands: restore and rebind need two machines' worth of state; the lanes' own tests run them.
