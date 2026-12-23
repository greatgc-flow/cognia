# Wave 1241 analysis: keep, reach and fill your data

Read at clean `dev` = `3eb5841`. Product references are relative to `src/cognia/` unless otherwise stated. Outcomes below come from the merged control flow. This refresh ran no tests.

## 1. Merged predecessors

CLAIM and MEASURE are merged. ANSWERS (`9707b6a`), STORAGE (`3eb5841`) and install coordination (`548202f`) are carried in PLAN's handover. Source remove, the search catalogue and semantic CLI are also merged. The public CLI selects `exact`, `fts` or `meaning`; `meaning` maps to CKS `hybrid` and `kb embed` prepares vectors (`cli/evidence.py:30-31,58,93,266-290`).

## 2. Today's folders and bindings

| Place | Selection and contents |
|---|---|
| Evidence service root | `COGNIA_HOME` or the global `--data-root` selects the entry (`cli/main.py:164-166`, `application/wiring.py:659-683`). Holds the authority `publication.sqlite`, `lease.sqlite3`, `evidence-receipts/` and local claim records (`application/evidence.py:173-178,510-529`, `storage/namespace.py:187-219`). |
| Import root | `[[evidence]].import_roots`. Holds user files, the `.cognia-root` marker, `capture.sqlite`, its own `publication.sqlite` and projections. `qualify_import_root` reads the marker (1–4096 bytes) before capture (`application/ingest.py:89-110`, `application/evidence.py:490-510,541-551`, `storage/publish.py:868-897`). |
| Config | `COGNIA_SERVICE_CONFIG`, else `%LOCALAPPDATA%\\cognia\\service.toml` (`application/policy_config.py:77-83`). Operator TOML stays outside the service and import roots. |
| Registry | `Path.home()/.cognia/namespaces` (`storage/namespace.py:24-25`). The forward binding stores a digest of the normalized authority location, the reverse binding stores a namespace digest. The registry cannot produce the old path. |
| Lab | `build_service` prepares the selected root and `root/lab`, then holds the separate `lab2:` claim at `lab/publication.sqlite` until the jobs store closes (`application/wiring.py:686-726`). A shared data root can also hold models, runtimes and jobs. |

The registry allows one authority per namespace per Windows account. Moving or copying evidence changes its normalized authority path, so the forward binding still refuses it (`storage/namespace.py:146-152,187-203`). Setup can provision another config entry. BACKUP owns the explicit registry switch and preserves actor, scopes and other settings, including the receipt actor check in `LocalEvidence._status` (`application/evidence.py:963-982`).

## 3. ROOTS entry points and current results

| Requirement | Merged path and current result | Red and owner |
|---|---|---|
| R1, R5–R7 | `cli/main.py:143-161,208-234` registers product verbs through `cli/product.py:23-64`. There is no `setup` parser. All test variants calling it stop with argparse `SystemExit(2)`. Existing `kb init` calls `LocalEvidence.init` (`application/evidence.py:179-180`), a successful stub with no setup writes. | T1–T3. L2 adds the product branch and config writer. |
| R2, R3 | After envelope validation, `cli/evidence.py:329-371` reaches `open_evidence` (`:203-212`). Successful config load checks existence and containment but skips ACLs. With a well-formed config and marked, populated import fixture, a service-root ACL rejection in the capture claim yields `NOT_FOUND` / `Not found.` via `Facade.execute` (`application/evidence.py:494-512`, `storage/namespace.py:76-107,324-359`, `application/facade.py:222-227`). A rejected import root can fail later during claim or publication. `kb init` still succeeds. `open_evidence` wraps any `PolicyConfigError` in unconfigured advice; that is the wrong path for a loaded entry with an ACL refusal. | T4. L2 owns the local opener and must cover direct verbs and product dispatch as well as evidence dispatch. |
| R2, R4 (web) | `cli/main.py:38-45,236-246` builds the lab before `_cmd_web`. If the selected data root fails qualification, `wiring.build_service` (`:686-710`) gives `storage_error` (`:602-621`), `STORAGE_UNAVAILABLE` / `Private storage is unavailable.` with generic action. If just an existing import folder fails the ACL, `_cmd_web` (`:93-105`) opens and mounts knowledge and reaches `serve`. | T5/T6. L2 owns CLI startup only. Both startup branches preserve classified and busy errors. |
| R4 (MCP and running transports) | `cli/evidence.py:373-397` opens the configured facade and reaches `anyio.run` even with an ACL-rejected import folder. Running requests execute through `LocalEvidence.execute` and `Facade.execute`; `NOT_FOUND` and `DENIED` remain canonical at `application/facade.py:222-246,255-264`. Web's lab doctor already drops private details (`tests/web/test_first_run.py:9-20`). | T6/T7. L2 changes only the local startup. Existing remote contracts are controls. |
| R8 | `_entry` requires strictly resolved existing import directories (`application/evidence_config.py:103-141,160-195`). `provision` returns no service if any entry has a missing import and `diagnose` names `INVALID_CONFIG_TYPE: evidence.import_roots` (`:213-273`). Thus a valid second entry and a new candidate append also fail. A missing service root alone may already load. | T8. L2 owns the single config scan for loading and diagnosis plus the writer's candidate check. |

## 4. Private folder boundary

`storage/publish.py:_managed_exists` (`:310-321`) rejects aliases and wrong kinds. `_qualify_tree` (`:495-508`) checks aliases from the anchor, then calls `_qualify` for the directory and its parent with the strict rule and higher ancestors with the ancestor rule. `storage/_ownership.py:_trusted_acl/_windows_private` (`:11-89`) allow trusted owners and approved ACEs, including narrowly limited rights above the boundary. The predicate can also return false when an ACL cannot be verified. Local advice therefore says permissions must be verifiably private, without naming an ACL principal. Classified native failures still escape `_qualify` (`publish.py:480-492`). `namespace._planned_directory/_provision/prepare_data_root` (`:35-73`) qualify each existing prefix, create with mode `0o700` and verify the result. Existing ACLs are never edited. Windows honors `0o700` for new directories starting at Python 3.12.4, so verification also matters on the earlier supported 3.12 patches.

A private child of a shared writable parent may still fail. The suggested repair is a fresh folder under the current user profile. An unplugged or renamed import folder is common on a PC. Only a verified missing import in another fully validated entry is inactive. The requested entry, malformed data, aliases, access errors and native I/O failures retain their existing refusal or storage paths. Duplicate and protected-location checks include inactive entries. The old TOML stays available for reconnecting the drive or selecting settings during BACKUP rebind.

The local preflight runs whenever the console opens a configured facade and costs path-depth metadata and ACL reads. Deduplicate the selected paths. Authority and publication opens still qualify at use time. The default programmatic opener and running transports omit the local preflight. Policy and remote result shapes stay in place. Setup writes only the small marker/config and creates private layout folders. It does not open a database or claim a namespace.

## 5. What a backup must hold

| Item | Where | Why | How to copy |
|---|---|---|---|
| all of each import root of the entry | documents | user files (added or not), `.cognia-root`, `capture.sqlite` (raw bytes of every captured revision), `publication.sqlite`, `projections/`, semantic sidecars | databases by SQLite backup (`storage/backup.py:126-131` `copy_sqlite_snapshot`); other files byte for byte |
| `publication.sqlite` | service root | approvals, namespace rows | SQLite backup |
| `lease.sqlite3` | service root | publication claims (`application/evidence.py:521-529`) | SQLite backup |
| `evidence-receipts/` | service root | publication receipts | byte copy |

Not in it: `-wal`, `-shm`, `-journal` files, lock files, `.namespace.binding`, the registry, `service.toml`, and everything else under a shared data root (models, runtimes, jobs).

- Projection manifests hold file hashes and, for the lexical database, `lexical_stat` = `[size, mtime_ns]` (written at `storage/publish.py:639`, read at `:703-719`: a match skips rehashing). Projection files must be copied byte for byte, because their hashes are checked; a SQLite backup of them would change the bytes. Restore sets `mtime_ns` from the manifest so the match holds, also when the backup drive is FAT or exFAT; a mismatch costs a rehash, not an error.
- Publication rows hold no absolute path (artifacts are found from the root), so a restored folder can live elsewhere.
- `capture.sqlite`, `publication.sqlite` (documents), `publication.sqlite` and `lease.sqlite3` (service) are the four databases that change after creation.
- Removed or replaced revisions stay in `capture.sqlite`, `raw` bytes and old generations (audit L1: nothing deletes them). The backup therefore contains them.
- `storage/portable.py` and `storage/snapshot.py` assume one authority folder and do not fit two roots. Only `copy_sqlite_snapshot` fits.
- The product `backup`/`restore`/`relocate` verbs (`cli/product.py:53-64`) have no policy route (`application/evidence_config.py:27-54`): they answer `DENIED` today. `LocalEvidence.execute` (`application/evidence.py:198-220`) installs unsupported handlers by default.

## 6. Folder ingest facts

- `capture_registered_file` (`application/ingest.py:113-184`) qualifies the source and reads at most 1 MiB. Its source check rejects links and junctions. The hard-link rule in `_check_component` applies only to managed files (`:52-86`), so the walk must check hard links. Same bytes and key return the stored receipt; different bytes under the same key produce `CONFLICT`.
- `plan_capture` in `storage/capture.py` compares the newest revision hash and matches exact path spelling. `application/refusal.py:45-64` normalizes separators and leading `./`. `Publisher.publish_capture` (`storage/publish.py:1008-1071`) compares the current publication and recognizes a deliberately removed source. Same key stays removed, a fresh folder-dispatch key can republish it. `LeaseStore.recover` (`runtime/leases.py:262-309`) already handles prior-process leases.
- The current capture store has no public path inventory. The source row holds `origin_kind`, `root_id`, `origin_key` and `namespace` (`storage/capture.py:40-49`).
- BACKLOG row 45 belongs to FOLDER, which already owns capture request construction. The latest first ingest took 50.7 s at full CPU load (brief). `_deadline` clamps to 30 s and `_request` uses that default (`cli/evidence.py:123-141`). The current admission timeout is retryable but gives API `deadline_at` advice (`application/guard.py:84-105`, `application/facade.py:267-286,350-357`). An in-flight deadline can also surface through lease/receipt handling (`application/ingest.py:312-318,383-398`, `runtime/leases.py:145-150`, `storage/publish.py:1189-1196`). F10 keeps the server contract and changes local capture request/expiry handling.

## 7. Cost

Measured by the lead on `46043d2` with `_pkg/tools/bench/kb_scale.py` (invented text, 60 lines per file, one process, busy host; `_pkg/tmp/scale-1000.txt`, `scale-again-300.txt`):

| Files | first add, total | add, mean per file near that size | one search | disk |
|---|---|---|---|---|
| 100 | 76 s | 0.75 s | 0.33 s | 2 MB |
| 300 | 257 s | 0.90 s | 0.93 s | 6 MB |
| 500 | | 1.0-1.1 s (400-800) | 2.34 s | 10 MB |
| 1,000 | 1,056 s | 0.89 s | 3.19 s | 19 MB |

- Publications: one per new or changed file. The add grows close to linearly to 1,000 files; no quadratic term shows.
- Repeating 300 unchanged files through single-file ingest cost 0.23 CPU seconds per file (about 69 CPU seconds for 300). The inherited wall-time note records 1.11 s without a reliable denominator, so use the CPU figure as the measured comparison. The present path reads the file and replays or stores its capture receipt, claims the namespace, recovers leases, parses and renders, and records routes. `LocalEvidence._capture` prepares once (`application/evidence.py:494-558`), then `Publisher.publish_capture` calls the trusted preparation again (`storage/publish.py:1038-1048`). The cached preparation is discarded after receipt completion (`application/ingest.py:383-396`), so the second preparation can reparse and render with completed batches. An unchanged publication creates no generation. FOLDER's proposed skip spends a read and hash after the inventory and pinned publication lookup and adds no capture receipt.
- These are historical baseline figures. The catalogue and semantic work have since merged, so the post-FOLDER gate uses a fresh timed run.


Claim, setup and help changes add no per-source cost. Backup and restore are linear in bytes: each file is read twice (copy, verify).

## 8. Audit 1225 (`_pkg/plan/audit-1225/REPORT.md`, present when this was written)

| Finding | Taken | Reason |
|---|---|---|
| H1 moved data folder stops capture (**confirmed on the host**, `repro/HOST-RESULT.txt`) | BACKUP | same as v1-gap H4. Its ask to name the old path cannot be met: the registry holds digests |
| M1 product verbs answer DENIED (confirmed) | BACKUP, HONEST | backup, restore, relocate replaced; the rest hidden |
| M2 full disk reads "Not found." (confirmed) | wave 1243 | merged STORAGE guidance, carried forward in PLAN |
| M3 agent sending back a snapshot is DENIED (confirmed) | merged ANSWERS | named snapshots |
| M4 agent cannot learn the envelope (confirmed) | merged ANSWERS | schema and grant discovery |
| L1-L6 | no | Low; L2 (unsupported views offered) is noted for HONEST's README only |

The audit has one High finding and it is confirmed, so nothing is marked "not yet confirmed".
