# Wave 1241 requirements: keep, reach and fill your data

Goal: one person follows the README on a clean Windows folder and ends with one knowledge base that the CLI, the web page and an agent share, that holds a whole folder of files, and that can be backed up, restored and moved.

Levels: **U** unit (pure function), **I** integration (real files and databases in a private temporary folder, the `publication_root` fixture, in process). All tests use invented text, a private temporary home and no network, GPU or model.

## CLAIM and MEASURE

Merged. CLAIM shares the CLI and web data root. MEASURE provides the opt-in scale test and reopen control, with the recorded figures in ANALYSIS §7.

## ROOTS: a private folder by one command

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| R1 | Set up a fresh user-owned folder with one command. | Run `kb setup <new folder>`, apply the printed `COGNIA_HOME`, write the example UTF-8 file, run the printed single-file ingest and search, and find its hit. The first ingest creates the knowledge binding. | I |
| R2 | Give one local remedy when a selected service or import folder fails the private-folder check. | On a structurally valid config with a rejected folder, local evidence and product commands exit 1 with retryable `UNAVAILABLE` and just the folder, reason and `kb setup` command. Web exits 1 with local `STORAGE_UNAVAILABLE`. Setup itself refuses an unsafe target before writing there. No conflicting setup or TOML-edit advice. | U, I |
| R3 | Preserve existing permissions and contents. | Existing folder ACLs compare equal after success and refusal. Nonempty unrelated folders and unsafe aliases are refused. Existing marker and TOML bytes survive a failed setup. | U, I |
| R4 | Keep diagnostics on the operator's console. | Refused web and MCP startup reach neither server. MCP stdout is empty. A running web or MCP request retains its generic public result and exposes no absolute folder path, OS exception, account/SID or setup instruction. | I |
| R5 | Repeat setup safely. | A second run for the same valid layout reports `config_written: false`, leaves every TOML and marker byte unchanged and prints usable next commands. | I |
| R6 | Publish only a loadable config. | An invalid existing file or candidate leaves the original bytes intact. A valid append preserves the old byte prefix, including comments, and both live entries load. A refused replace leaves the prior file and no staged file. | I |
| R7 | Switching knowledge bases is explicit. | Setting up a second layout preserves all binding records. Its instructions explain that switching an already bound account needs `kb rebind` from BACKUP. No automatic rebind or claim. | I |
| R8 | A disconnected import folder affects only its own configured service. | With a structurally valid entry at another service root whose import folder is absent, local commands on the live root and setup of a new root succeed, and the stale entry stays byte-identical. Selecting the stale root still gives its current `UNAVAILABLE` diagnostic. Duplicates, config containment, bad fields and non-absence errors retain their current handling. BACKUP reuses the same loader for rebind. | I |

## BACKUP: backup, restore, move

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| B1 | Complete copy, settings included | restore of a backup followed by `kb rebind` gives the same search hits, traces and job status as the source, and an entry with the same namespace, actor, scopes, role, policy epoch, policy, profile, root id, root names and semantic settings; tested with a non-default actor | I |
| B2 | All or nothing | a fault injected at any copy step leaves no folder at the destination name | I |
| B3 | Only into an empty place | a non-empty destination (backup or restore) is refused, its content untouched; an existing empty folder is accepted and ends up holding the result | I |
| B4 | Every hash checked first | one changed, missing or extra file makes restore fail and leave no restored folder | I |
| B5 | No escape | a manifest path that is absolute or has `..` is refused before any write | I |
| B6 | No torn database | backup is refused while another writer holds the claim | I |
| B7 | Explicit rebind | restore changes no registry file and no `service.toml`; `kb rebind` does | I |
| B8 | Moved and restored work | with the original data folder, service root and import folders no longer at their old paths (renamed for the move, deleted for the restore), after `kb rebind` a new file is added and found (audit H1, v1-gap H4), and the web service builds on the moved or restored folder where it had run before | I |
| B9 | Old place is told | after rebind, adding in the old folder returns `CONFLICT` with a text naming `kb rebind` | I |
| B10 | Only knowledge data | a shared data root's models, runtimes and jobs are not in the backup | I |
| B11 | Plain words | backup output and README say it holds the documents, also removed ones still in history, and is not encrypted | U |
| B12 | Writable external or non-private backup destination | backup into a folder that `publish._private` rejects (patched for that subtree only) succeeds, restores and gives the same hits. No snapshot folder from the run remains after success or a handled fault. | I |

## FOLDER: a whole folder

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| F1 | One command | `kb ingest --root-id documents` adds every eligible file at any depth | I |
| F2 | A result per file | every walked file appears once with `added`, `updated`, `unchanged`, `skipped`, `failed` or `missing` | I |
| F3 | Unchanged costs no publication | a second run reports all `unchanged`, calls no capture (spy) and adds no generation or receipt row | I |
| F4 | Change and change back | A to B to A ends with A searchable and B not | I |
| F5 | Safe after a power cut | a run killed between capture and publish, run again, ends with every file searchable once | I |
| F6 | Selection | hidden, link, junction, hard-linked, empty, over 1 MiB and non-UTF-8 files are skipped with a reason and never stored; a link out of the folder is never followed | U, I |
| F7 | Disappeared | reported as `missing`; its search hits stay | I |
| F8 | Busy or classified storage failure stops the walk | the first `BUSY_TEXT` or any of the four STORAGE messages stops the run; that file and the rest are `not_run`; exit 1 | U |
| F9 | Cost stated | one publication for each new, changed, recaptured removed or previously unpublished file | I |
| F10 | Allow a slow first ingest on a busy PC (BACKLOG row 45) | Both forms of `kb ingest` allow 120 s per capture. An expired capture gives a retryable `TIMEOUT` with “The PC is busy. Run the same command again.” in single-file output or the folder file result. | I |

## README and HONEST

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| H1 | Help lists only what works | every `kb` verb shown by `kb --help`, run on a configured home, returns a code other than `DENIED` and `UNSUPPORTED_CAPABILITY`; the list is read from the parser, not typed in the test | I |
| H2 | New verbs cannot slip in | a verb added with help text but no sample in the test fails the test | U |
| H3 | README from zero | install, setup, folder add, search, web, MCP client entry with `--data-root`, backup, restore, move, upgrade, not built, no encryption | U (text), I (every ```console block `cognia` line runs; setup, web, MCP, backup, restore and rebind stand in ```bat or ```json blocks and have a parser check before README merges) |

## What must not change

1. The private-folder rule: `_trusted_acl` accepts and rejects exactly what it does today.
2. CKS v1 contracts: no new error code, warning code or result field of `capture`.
3. Single-file `kb ingest` with `--relative-path` and `--idempotency-key`: same result data (`tests/application/test_evidence.py` `test_mfx01_restart`), same three help strings (`tests/kb_user/test_start_messages.py:113-123`), with F10 changing only deadline and expiry guidance.
4. `kb init` stays a stub that writes nothing. A local folder refusal happens before the stub runs.
5. `publish.py`, `storage/generation.py` and `domain/` are not edited by this wave.
6. No new runtime dependency, service, scheduler or backup encryption.
7. `jobs`, `compare`, `report`, `prune-preview` behave as today with the merged lab lock and storage mapping.
