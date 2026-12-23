# Wave 1241 requirements: keep, reach and fill your data

Goal: one person follows the README on a clean Windows folder and ends with one knowledge base that the CLI, the web page and an agent share, that holds a whole folder of files, and that can be backed up, restored and moved.

Levels: **U** unit (pure function), **I** integration (real files and databases in a private temporary folder, the `publication_root` fixture, in process), **P** process (child `cognia` process), **M** measurement (opt-in, not in the normal suite). All tests use invented text, a private temporary home and no network, GPU or model.

## CLAIM: one folder for CLI and web

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| C1 | CLI first, then web | after `kb ingest`, building the web service on the same data root succeeds | I |
| C2 | Web first, then CLI | on a folder carrying the old lab claim, `kb ingest` returns `ACCEPTED` with no manual step | I |
| C3 | CLI works while the web runs | with the web service held, `kb ingest` and `kb search` succeed | I |
| C4 | One web per data root | a second `cognia web` or `jobs` on the same root reports the existing `BUSY` message | P |
| C5 | Busy is not "Not found." | an add while another writer holds the claim returns `UNAVAILABLE`, `retryable: true`, the busy text | I |
| C6 | Nothing moved or lost | after adoption the same files exist at the same paths; only `.namespace.binding` changes | I |
| C7 | Adoption is narrow | a folder reserved by any other namespace, or `local` claimed elsewhere, is still refused | I |

## ROOTS: a private folder by one command

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| R1 | A clean start | `kb setup <new folder>` then the printed `COGNIA_HOME`, `kb ingest`, `kb search` all succeed | I |
| R2 | Refusal names folder, reason, command | with an open-ACL root, any `kb` command and `web` report all three; exit 1 | I |
| R3 | No permission change | the ACL of every existing folder is byte-equal before and after setup, also when it refuses | I |
| R4 | No leak to remote callers | `web` and `kb mcp` refuse to start and print locally; no HTTP response or MCP protocol message carries a path, account name or SID | U, I |
| R5 | Setup is safe to repeat | a second run changes no byte of `service.toml` | I |
| R6 | A broken config is never written | if the new file would not load, the old bytes remain and exit is 1 | I |
| R7 | Second knowledge base is explicit | setup never rebinds; it says that `kb rebind` is needed | I |
| R8 | A lost folder disables only itself | with a `service.toml` entry whose import folder no longer exists (and another service root), `kb setup`, `kb rebind` and every other entry's `kb` commands work; with `--data-root` equal to the stale entry's own service root, the refusal is the same as today | I |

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
| B12 | Any destination the user can write | backup into a folder that `publish._private` rejects (patched for that folder only) succeeds, restores and gives the same hits; no snapshot folder is left in the service root after success or a fault | I |
| B11 | Plain words | backup output and README say it holds the documents, also removed ones still in history, and is not encrypted | U |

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
| F8 | Busy stops | the first busy result stops the run; the rest is listed as `not_run`; exit 1 | U |
| F9 | Cost stated | publications per run = new + changed files, plus files a killed run left unpublished | I |

## MEASURE

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| M1 | Comparable numbers | one line per size (100, 300, 1,000) with commit, add seconds and CPU, second-run seconds, search seconds, MB | M |
| M2 | Bounded | stops at its time limit and prints what it reached | M |
| M3 | Not in the normal suite | skipped unless `COGNIA_MEASURE=1` | U |
| M4 | Upgrade check | a store made through the public commands, reopened, keeps its hits (v1-gap L3 within the current format) | I |

## HONEST

| Id | Requirement | Acceptance | Level |
|---|---|---|---|
| H1 | Help lists only what works | every `kb` verb shown by `kb --help`, run on a configured home, returns a code other than `DENIED` and `UNSUPPORTED_CAPABILITY`; the list is read from the parser, not typed in the test | I |
| H2 | New verbs cannot slip in | a verb added with help text but no sample in the test fails the test | U |
| H3 | README from zero | install, setup, folder add, search, web, MCP client entry with `--data-root`, backup, restore, move, upgrade, not built, no encryption | U (text), I (every ```console block `cognia` line runs; setup, web, MCP, backup, restore and rebind stand in ```bat or ```text blocks, checked as text) |

## What must not change

1. The private-folder rule: `_trusted_acl` accepts and rejects exactly what it does today.
2. CKS v1 contracts: no new error code, warning code or result field of `capture`.
3. Single-file `kb ingest` with `--relative-path` and `--idempotency-key`: same result data (`tests/application/test_evidence.py` `test_mfx01_restart`), same three help strings (`tests/kb_user/test_start_messages.py:113-123`).
4. `kb init` stays a stub that writes nothing.
5. `publish.py`, `storage/generation.py` and `domain/` are not edited by this wave.
6. No new runtime dependency, service, scheduler or backup encryption.
7. `jobs`, `compare`, `report`, `prune-preview` behave as today apart from the lab lock.
