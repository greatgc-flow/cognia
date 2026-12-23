# Wave 1241 analysis: keep, reach and fill your data

Read at `dev` = `aa947087761eef13d77e8824993a56c9f51e70d0` (from `.git/refs/heads/dev`). Paths are under `cognia/src/cognia/` unless they start with `cognia/`, `tests/`, `_pkg/`.

## 1. What is merged, what is not

| Item | State on `dev` | Evidence |
|---|---|---|
| 1237 reasons, start messages, busy message | merged | `application/refusal.py`, `wiring.py:591-603` |
| semantic config, 1239 semantic-publish; 1240 carry, doctor, search-scope, search-stamp | merged | `publish.py:734-737` uses `semantic_store`; `:1512` `damaged_pinned`; `:677-690` reads `lexical_stat` |
| 1237 capture-truth, anchor-origin | merged | `application/evidence.py:109-115` `LINES_NOT_SEARCHABLE` |
| 1237 source-remove | not merged | no `unpublish_source`, no `kb remove`, no `SOURCE_FILE_MISSING` |
| 1239 semantic-service, -cli | not merged | `--mode` accepts `exact`, `fts` only (`cli/evidence.py:47`) |
| 1243 ANSWERS, SURFACE, PYRANGE | not merged | shared files: `PLAN.md` |

## 2. Today's folders and bindings

Two roots and one per-user registry.

| Place | Named by | Holds |
|---|---|---|
| service root | `[[evidence]] service_root`, must equal `--data-root` (`evidence.py:77-79`) | `publication.sqlite`, `lease.sqlite3`, `evidence-receipts/`, `.namespace.binding`, `.namespace.lock` |
| documents (import) root | `[[evidence]] import_roots` | the user's files, `.cognia-root`, `capture.sqlite` (`evidence.py:321`), `publication.sqlite` and `projections/`, lock files |
| registry | `~/.cognia/namespaces` (`namespace.py:24`) | `<sha(ns)>.binding`, `<sha(ns)>.lock`, `.claims.lock` |
| config | `COGNIA_SERVICE_CONFIG`, else `%LOCALAPPDATA%\cognia\service.toml` (`policy_config.py:77-83`) | `[[evidence]]`, `[policy]`, `[slo]` |

The default data root (`COGNIA_HOME` or `~/.cognia`, `cli/main.py`) also holds lab data: models, runtimes, jobs and the registry itself.

Bindings (`namespace.py:177-202`, `_claim`):

1. Lock `<authority folder>/.namespace.lock`, then `<registry>/<key>.lock`, `key = sha256(namespace)`.
2. **Forward** `<registry>/<key>.binding` = sha256 of `normcase(<authority file>)`. Checked first; a different digest raises `NotFound` (`:184`, `:145-151`).
3. **Reverse** `<authority folder>/.namespace.binding` = sha256 of the namespace (`:185`).
4. If either is absent: every row with a `namespace` column in the authority must have this namespace (`:163-174`); under `.claims.lock` no other registry entry may name this location (`:192-198`).

Consequences:

- One location per namespace per Windows account. The registry stores digests only, so no message can name the other location.
- The web page builds its service with namespace `lab:<normcase root>` on `<root>/publication.sqlite` (`wiring.py:677-681`). The CLI adds files with namespace `local` on `<service_root>/publication.sqlite` (`evidence.py:288-289`). Same file, two namespaces: whichever ran first owns the folder (H1).
- A web-first folder holds no namespace rows. `migrate` (`migrations.py:50-58`, `:120-155`), `initialize_capture` and `namespace_import` create empty tables only. So step 4 passes for `local` once the lab records are ignored. Lab code does nothing else with `publication.sqlite`.
- A copied or moved folder has a reverse binding for `local` but the registry names the old path: forward check fails. Capture stops for good (H4; audit-1225 H1).
- Two namespaces cannot share a registry entry, but lab entries accumulate one per data root.

## 3. Who calls what

| Caller | Call | Needs a claim |
|---|---|---|
| `cognia web`, `jobs`, lab commands | `wiring.build_service` `:664-692` → `open_namespace("lab:…")` | today yes; keeps it until the service closes |
| `kb ingest`, `kb reindex` | `cli/evidence.py` `_dispatch`/`_reindex` → `facade.execute`/`dispatch("capture")` → `LocalEvidence._capture` `:272-335` → `open_namespace("local")` | yes |
| `kb search`, `trace`, `read`, `context`, `job`, `doctor` | `LocalEvidence` read handlers `:160-191` | no |
| web `/api` evidence calls, `kb mcp` | `facade.execute(..., client="web"/"mcp")` | only for capture |

`build_service` turns `NotFound` into a `LabError` (`wiring.py:686-689`; `NamespaceBusy` is re-raised). `facade.py:146-149` turns any `NotFound` that is not `Refused` into `NOT_FOUND`, including `NamespaceBusy`. So a busy knowledge base reads "Not found." today. `ErrorCode` (`contracts/cks/v1/common.schema.json:157-177`) has no `BUSY`; `UNAVAILABLE` exists. `WarningCode` in the same file is also an enum.

Tests that replace these calls: `tests/storage/test_namespace.py:185-192` and `tests/application/test_policy_config.py:428` patch `wiring.open_namespace`; `tests/application/test_evidence.py:202,283` and `tests/application/test_ingest.py:1262` patch `evidence.open_namespace` (not affected). `tests/cli/test_first_run.py:30-60` holds the lab namespace and expects a child `jobs` command to report busy. `tests/storage/test_namespace.py:28-56,129-148,196-210` assert a registry binding or `publication.sqlite` after `build_service`. `tests/application/test_wiring.py:136` asserts the claimed path. `tests/storage/test_namespace.py:658-741` lists every SQLite connect site and database name, so a new one would break it. `tests/cli/test_product.py` lists the `backup`, `restore` and `relocate` routes.

## 4. The private-folder rule (H2)

- `_ownership.py:9-37`: a path is private when its owner and every granting entry is the process account, SYSTEM, Administrators or TrustedInstaller. An ancestor may also grant read and add-child (`0xA01200A9 | 0x06`); inherit-only entries on an ancestor are skipped.
- `publish.py:470-495` `_qualify`/`_qualify_tree`: every folder from the parent of the target up to the drive is checked; above the boundary with the ancestor rule.
- A folder that grants `Authenticated Users` Modify (normal for folders made at a drive root) fails even as an ancestor. Nothing below it can qualify. A repair command must therefore create under a clean place such as the user profile, not beside the refused folder.
- `mkdir(mode=0o700)` sets a private ACL on Python 3.12.4 and later, not on 3.12.0-3.12.3. Creation must be verified afterwards.
- The refusal reaches the user as "Not found." (`publish.py` raises `NotFound("Publication path unavailable")`; `facade.py:146-149`).
- One invalid `[[evidence]]` entry disables all of them (`evidence_config.py:236-253`). A duplicate `service_root`, or a config file inside the data root, does too.

**What that does to move and restore.** `_entry` requires each import root to exist (`:174-176`; `service_root` is not required to, `:181`). Walk: `kb setup` wrote entry A for `A\service` and `A\documents`. The user renames `A` to `B` (move), or deletes `A` and restores to `B`. Entry A now raises, so (1) any candidate file made by appending entry B fails to load and would not be written, and (2) `kb setup` of a third folder fails the same way; so does every other knowledge base in the file. Hence R8: an entry with a missing import folder and another service root is skipped (`DESIGN.md` §2). Nothing is removed, so a detached drive loses nothing.

**Settings.** Actor, scopes, role, policy epoch, root list and semantic settings live only in that entry, not in the data. `job status` answers "not found" when the receipt's actor differs from the entry's (`evidence.py:581-585`), so a default entry would hide earlier jobs. The manifest therefore carries them; for a move without backup, the registry's forward digest of the old `publication.sqlite` picks the old entry exactly (`namespace.py:145-151`).

## 5. What a backup must hold

| Item | Where | Why | How to copy |
|---|---|---|---|
| all of each import root of the entry | documents | user files (added or not), `.cognia-root`, `capture.sqlite` (raw bytes of every captured revision), `publication.sqlite`, `projections/`, semantic sidecars | databases by SQLite backup (`storage/backup.py:126-131` `copy_sqlite_snapshot`); other files byte for byte |
| `publication.sqlite` | service root | approvals, namespace rows | SQLite backup |
| `lease.sqlite3` | service root | publication claims (`evidence.py:299`) | SQLite backup |
| `evidence-receipts/` | service root | publication receipts | byte copy |

Not in it: `-wal`, `-shm`, `-journal` files, lock files, `.namespace.binding`, the registry, `service.toml`, and everything else under a shared data root (models, runtimes, jobs).

- Projection manifests hold file hashes and, for the lexical database, `lexical_stat` = `[size, mtime_ns]` (written at `publish.py:619`, read at `:677-690`: a match skips rehashing). Projection files must be copied byte for byte, because their hashes are checked; a SQLite backup of them would change the bytes. Restore sets `mtime_ns` from the manifest so the match holds, also when the backup drive is FAT or exFAT; a mismatch costs a rehash, not an error.
- Publication rows hold no absolute path (artifacts are found from the root), so a restored folder can live elsewhere.
- `capture.sqlite`, `publication.sqlite` (documents), `publication.sqlite` and `lease.sqlite3` (service) are the four databases that change after creation.
- Removed or replaced revisions stay in `capture.sqlite`, `raw` bytes and old generations (audit L1: nothing deletes them). The backup therefore contains them.
- `storage/portable.py` and `storage/snapshot.py` assume one authority folder and do not fit two roots. Only `copy_sqlite_snapshot` fits.
- The product `backup`/`restore`/`relocate` verbs (`cli/product.py:53-64`) have no policy route (`evidence_config.py:25-34,43-52`): they answer `DENIED` today. `application/evidence.py:151-154` has no handler.

## 6. Folder ingest facts

- `capture_registered_file` (`ingest.py:113-184`): file must be at most `_MAX_CAPTURE_BYTES` = 1,048,576 (`:48`); links, junctions and non-regular files are refused (`:52-86`). A hard-linked source file is **not** refused today: `_check_component` tests `st_nlink != 1` only when `managed` (`:57`), and `_check_source` (`:61-86`) does not set it, so the folder walk needs its own check. Bytes are committed to `capture.sqlite` before parsing. Same idempotency key with same content returns the stored receipt (`:158-165`); different content is `CONFLICT` (the idempotent return is now `:159-165`).
- `plan_capture` (`capture.py:323-341`): a source is matched by exact path spelling; `new_revision` only when the latest hash differs. `spell()` (`refusal.py:45-64`) normalizes `\` and `./` but not case.
- `publish_capture` (`publish.py:913`): unchanged content gives reason `current` or `published` and no new generation. So a second run over unchanged files publishes nothing, whatever key is used.
- `leases.recover()` (`runtime/leases.py:262-296`) adopts rows of an earlier process at once, so a run killed mid-file can be repeated without waiting the 60 s lease time.
- `kb remove` (planned, `_pkg/plan/wave-1237/DESIGN.md` §5) republishes a removed source when the same bytes are added again. A folder run over a removed file that is still on disk adds it again.
- No public method lists captured paths. The `source` table has `origin_kind`, `root_id`, `origin_key`, `namespace` (`capture.py:40-49`).

## 7. Cost

Measured by the lead on `46043d2` with `_pkg/tools/bench/kb_scale.py` (invented text, 60 lines per file, one process, busy host; `_pkg/tmp/scale-1000.txt`, `scale-again-300.txt`):

| Files | first add, total | add, mean per file near that size | one search | disk |
|---|---|---|---|---|
| 100 | 76 s | 0.75 s | 0.33 s | 2 MB |
| 300 | 257 s | 0.90 s | 0.93 s | 6 MB |
| 500 | | 1.0-1.1 s (400-800) | 2.34 s | 10 MB |
| 1,000 | 1,056 s | 0.89 s | 3.19 s | 19 MB |

- Publications: one per new or changed file. The add grows close to linearly to 1,000 files; no quadratic term shows.
- Adding 300 unchanged files again through the single-file path: 0.23 CPU s per file (1.11 s wall on a host at 100% CPU). The whole pipeline runs before `publish_capture` answers `current`. The folder add therefore skips a file that is already published with the same hash (`DESIGN.md` §4); it then costs one read and one hash.
- Search time grows with the number of files; wave 1240 INDEX and RANKIDX own that.

Claim, setup and help changes add no per-source cost. Backup and restore are linear in bytes: each file is read twice (copy, verify).

## 8. Audit 1225 (`_pkg/plan/audit-1225/REPORT.md`, present when this was written)

| Finding | Taken | Reason |
|---|---|---|
| H1 moved data folder stops capture (**confirmed on the host**, `repro/HOST-RESULT.txt`) | BACKUP | same as v1-gap H4. Its ask to name the old path cannot be met: the registry holds digests |
| M1 product verbs answer DENIED (confirmed) | BACKUP, HONEST | backup, restore, relocate replaced; the rest hidden |
| M2 full disk reads "Not found." (confirmed) | wave 1243 | its D5 gives this wave two edits (`PLAN.md`, shared files) |
| M3 agent sending back a snapshot is DENIED (confirmed) | wave 1243 | agent envelope, not this wave |
| M4 agent cannot learn the envelope (confirmed) | wave 1243 | `mcp/stdio.py`, not this wave |
| L1-L6 | no | Low; L2 (unsupported views offered) is noted for HONEST's README only |

The audit has one High finding and it is confirmed, so nothing is marked "not yet confirmed".
