# Wave 1241 requirements

Base for this refresh is `product/`, dev `3eb5841` plus approved ROOTS and TIE-ORDER. One person on a PC can ingest their own plain local folders and keep, restore or move their knowledge base. Acceptance uses invented data, private fixtures and the real CLI unless explicitly a parser or storage check.

CLAIM, MEASURE, ANSWERS and STORAGE are merged. ROOTS — Merged handover against the staged product. Its integration with TIE-ORDER still awaits the lead’s full suite. See ANALYSIS for the shipped interfaces used below.

## BACKUP

| ID | Requirement | Acceptance |
|---|---|---|
| B1 | Make a verified copy of the selected knowledge base and its entry settings. | After restore and rebind, the same search, trace and existing job-status requests work. An entry with a non-default actor, multiple scopes and roots, and semantic settings keeps every configured non-path field and root name. Captured history, removed versions and current files not yet ingested survive. |
| B2–B3 | Publish a complete folder at an absent or empty destination. | A non-empty destination retains its contents. An empty one works on Windows. An ordinary disk write failure publishes no partial result and cleans up the run’s staging folder. |
| B4–B5 | Verify the backup before restoring. | Reject missing, extra or changed files, duplicate or unsafe manifest paths, and links, junctions and hard links. Resolve Windows drive names, alternate spellings and reserved names defensively before any output directory creation. Leave input bytes and existing destination contents intact. |
| B6 | Hold the normal evidence writer claim for a consistent backup. | A held claim gives retryable busy advice without publishing a backup. An unused setup backs up and restores with absent optional databases. |
| B7–B9 | Switch bindings only on explicit `kb rebind`. | Restore leaves the registry and `service.toml` byte-identical. Rebind works after the original is gone, and after renaming a setup layout with the stale entry still in TOML. In both cases add and find a new file, then start the local web service. If an older copy remains, its next CLI write gives `CONFLICT` and rebind advice. Repeating rebind is safe. |
| B10–B12 | Copy knowledge data to an ordinary writable backup folder or drive. | Backup excludes host lab jobs, models, runtimes and credentials/config files outside the knowledge roots. A destination rejected by the private SQLite opener works through a private snapshot. Output and later README say the backup includes captured history, including removed versions, and is unencrypted. Restore requires private storage. |

## FOLDER

| ID | Requirement | Acceptance |
|---|---|---|
| F1–F2 | `kb ingest --root-id documents` adds eligible files at every depth in a stable order. | One outcome per considered relative file path: `added`, `updated`, `unchanged`, `skipped`, `failed`, `missing` or `not_run`. Report skipped directory boundaries once. Both single-file options still ingest one file. Exactly one option gives an actionable `INVALID_REQUEST`. |
| F3–F4 | Skip an unchanged, currently published version and index edited files. | The second run calls no capture and adds no capture receipt or generation. A→B→A produces revision 3 and only A is found. The skip stays inside the authorized scope partition and current publication. |
| F5, F7, F9 | Recover unpublished captures on rerun and leave missing files searchable. | After an ordinary interrupted publication, rerun publishes the existing revision once. A removed file still present is added again. A previously captured file gone from disk is `missing`; the hits stay. For current-format healthy storage, each new, changed, unpublished or re-added source costs one publication. |
| F6 | Walk plain UTF-8 text safely. | Ignore managed state. Skip hidden entries, links and junction boundaries, hard links, unsafe names, non-files, empty files, files over 1 MiB and malformed UTF-8. Test eligible siblings and verify skipped bytes never reach capture. |
| F8 | Stop on evidence writer busy or classified storage failure. | Mark the current and remaining entries `not_run` with the retryable cause. Exit 1. Other per-file failures can continue. Command-wide preflight or inventory I/O failure uses the ordinary failure envelope. |
| F10 | Give interactive ingest more time on a busy PC (BACKLOG row 45). | Both forms use 120 seconds per capture. A 50.7-second delay fits. Expiry gives retryable `TIMEOUT` with `The PC is busy. Run the same command again.` in the single-file error or the folder file result. Automate with one clock-driven test. |

## README and HONEST

| ID | Requirement | Acceptance |
|---|---|---|
| H1–H2 | Help lists working verbs and requires a sample for each listed verb. | Discover the names from the real parser. Every sample on a configured home returns a code other than `DENIED` or `UNSUPPORTED_CAPABILITY`. Adding a helped verb without a sample fails the check. |
| H3 | README covers install, setup, ingest, search, web, read-only MCP with `--data-root`, backup, restore, move, upgrades and feature limits. | The existing manual quickstart’s `console` commands run through its current test. The added `bat` and `json` examples parse through the real parser before the README is merged. Include the backup history and unencrypted disclosure. |

The private ACL predicate, canonical denial and miss text, remote redaction, CKS v1 requests and results, and ordinary point-of-use qualification stay in force. `kb init` stays a stub. Single-file ingest keeps its arguments, result data and help wording. There are no new dependencies. The lanes leave `publish.py`, `storage/generation.py`, `application/ingest.py`, contracts and domain code unedited.
