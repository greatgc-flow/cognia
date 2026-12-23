# Audit 1225: data over its whole life, and the MCP surface

**Verdict: not ready for long daily use or for an unattended agent.** Capture stops after the data folder moves, and agents get errors that do not help.
**Counts: High 1, Medium 4, Low 6.** No path found where private text reaches a client without a grant.
Base: `cognia` dev at 7abb388, read-only. Repro run on 2026-12-23: 38 tests, 11 expected failures, 27 passes.
Run: `python -m pytest repro -q -p no:cacheprovider` (from this folder). Harness limits are at the end.

All paths below are under `cognia/src/cognia/`. No finding here is fixed by a lane in wave-1237, 1239 or 1240 (checked by search).

## High

### H1. After the data folder moves, capture stops for good
- Where: `storage/namespace.py:181-200` (two-way binding of namespace and path), `application/evidence.py:274`, `application/wiring.py:677-689`.
- Steps: capture notes. Move or restore the data folder to another drive or path. Run `kb ingest`.
- Result: "Not found." Search and read still work. The lab service (web, jobs) says "Private storage is unavailable" and advises fixing permissions.
- Same cause: a second data folder for the same Windows user cannot capture.
- Way out: move the folder back to the old path, if that drive still exists. Otherwise none that is documented.
- Evidence: RUN, `repro/test_h1_moved_folder.py` (3 tests fail: NOT_FOUND, NOT_FOUND, LabError STORAGE_UNAVAILABLE).
- Fix: let a namespace re-bind when the old location no longer holds its authority, or add an explicit re-bind command. Name the old path in the error.
- Tried to disprove: found no re-bind command in source or docs. The old path works again. The same path on a new PC works. Another namespace is not usable from the template. Deleting hash-named binding files by hand may work, but nothing tells a user that.

## Medium

### M1. `kb backup`, `kb restore` and `kb relocate` are listed but always answer "Denied."
- Where: `cli/product.py:53-64` (commands), `application/evidence_config.py:25-34` and `:43-52` (no route, so the policy refuses).
- Steps: run `kb --help`, then run one of the three as the owner.
- Result: FAILED, DENIED, "Denied.", exit 1. The user thinks they lack a right. There is no backup path in the product.
- Way out: copy the folder by hand. Restoring the copy to another path then hits H1.
- Evidence: RUN, `repro/test_m_backup.py` (3 tests fail). READ: compile, approve, correct, audit and wiki open are refused the same way.
- Fix: wire them, or hide them and answer "Unsupported". Document how to back up and restore.
- Tried to disprove: the owner role changes nothing, because the action has no route. `application/portable.py` and `storage/backup.py` are not wired to these commands.

### M2. A full disk is reported as "Not found." or as a permanent failure
- Where: `storage/publish.py:469-476` (any OSError inside the whole publish block becomes NotFound), `application/evidence.py:307-317`, `cli/evidence.py:313-315`.
- Steps: run `kb ingest` with no free space.
- Result: a failed file write gives NOT_FOUND "Not found.". A failed SQLite write gives PERMANENT_FAILURE, not retryable.
- Way out: free space and run again. This works.
- Evidence: RUN, `repro/test_m_disk_full.py` (2 tests fail). The same OSError path covers a lock PermissionError (READ).
- Fix: keep the `try` around path qualification only. Map ENOSPC, SQLITE_FULL and other I/O errors to a retryable UNAVAILABLE that names storage.
- Tried to disprove: no other layer rewrites the message. The failures are injected errors, not a really full disk.

### M3. An agent that sends back the snapshot it received is denied
- Where: `application/evidence.py:136-139` (identity snapshot is always "latest"), `application/guard.py:118-119` (request snapshot must equal it). The pin code at `facade.py:210-214` never sees the request's value.
- Steps: call `kb_search`. Put the returned `snapshot` into `kb_read`, `kb_evidence` or `kb_context`.
- Result: DENIED, "Denied.".
- Contract says a request takes `"latest" or manifest id` (`docs/contracts/CKS_CONTRACTS_W0.md:120`). `docs/DECISIONS.md:87` tells a client to resume with the returned manifest.
- Way out: always send "latest". The error does not say so, and neither does a tool description.
- Evidence: RUN over the real MCP server, `repro/test_m_mcp_agent.py::test_snapshot_returned_by_search_is_accepted_by_read` fails. The control with "latest" passes.
- Fix: when the identity selector is "latest", accept the current manifest id and pin from the request. Answer SNAPSHOT_EXPIRED for an older one.
- Tried to disprove: `tests/application/test_guard.py:101` rejects a snapshot that differs from a pinned identity. The fix keeps that, because it applies only to a "latest" identity. Found no decision that asks the product to refuse its own manifest id. The CLI and web always send "latest", so only agents meet it.

### M4. An agent cannot learn the envelope from the server, and errors do not say what is wrong
- Where: `mcp/stdio.py:23-34` (one-line descriptions), `application/facade.py:87-102` and `:199-200` (message is the code word), `application/guard.py:120-122`.
- Steps: connect an agent with only the tool list. It must write namespace, scope_ids, snapshot, deadline_at and budget itself.
- Result: a wrong namespace or scope gives "Denied.". A missing field gives "Invalid request." with no field name. `kb_capabilities` needs the same envelope, so it cannot help.
- The same applies to a deadline over a configured cap: "Budget exhausted." (READ).
- Way out: a person writes the values into the agent's instructions. A template setup uses "local" for both, which an agent may guess.
- Evidence: RUN, `test_agent_can_learn_the_namespace` and `test_missing_field_is_named` in `repro/test_m_mcp_agent.py` fail.
- Fix: put the served namespace, scope ids and `"latest"` into the tool descriptions or schema defaults. Name the failing field in INVALID_REQUEST. Both reveal only what this server already grants.
- Tried to disprove: no MCP resource or prompt exists. The schema gives patterns only. The README says nothing about these values. The client-written envelope is a wave-1234 decision; this finding is about discovery and error text, not that decision.

## Low

- L1. No code deletes old generations, raw blobs or receipts (`storage/publish.py`: no unlink, rmtree or DELETE). Disk use only grows, and a removed source's bytes stay on disk. READ.
- L2. The request schemas offer views and modes that the server refuses with "Unsupported capability." (`application/evidence.py:339-340`, `:457-458`). READ.
- L3. With nothing indexed, search answers OK with no hits and LEXICAL_ONLY, the same as "no match". `capabilities` says nothing about the index, namespace or scopes. READ.
- L4. `kb mcp` loads grants once at start. A removed scope stays usable until the server restarts (`application/evidence_config.py:69-70`). READ.
- L5. Redaction changes text such as `token = 4096` to `[REDACTED]` with no warning (`application/redact.py:8-13`). Redaction itself is decided; the missing warning is the point. READ.
- L6. `requires-python >=3.12`, but code calls `PureWindowsPath.is_reserved`, which newer Python lacks (for example `application/refusal.py:61`). READ; the harness needed a shim.

## Exotic or hostile paths (no severity)

- None found that is worth listing.

## Seen, not counted

- `kb job status` always shows PROJECTING: audit-1224 M1, lane in wave-1237.
- The web knowledge page still offers Wiki, Evidence and Wiki lineage views that always fail, and "Wiki" is the default. Keeping them is decided (wave-1234 D3).
- MCP answers use `structured_content` with empty `content`: decided. A client that reads only `content` would see nothing (not tested).
- Tool schemas use `$ref` to URN ids inside `$defs`. Whether every model host resolves them is not tested.

## Checked and found sound

- Interrupted capture (no space, SQLite full, power cut after capture, stage or swap): the next run recovers. RUN, 18 tests.
- Hard process kill at four steps, same or new key: the next run recovers. RUN, 8 tests.
- Schema migration ledger (`storage/migrations.py`). READ.
- Job and lease stores refuse a newer schema version. READ. The "rebuild required" rule for very old data is decided.
- Clock moved back: found no product path that loses or corrupts data. READ.
- No growing log files: the product writes none. READ.
- MCP offers only five read tools; other names are unknown to the server. READ.
- MCP control: a correct envelope can search and read a captured note. RUN.
- MCP result size: at most 100 hits, hits carry no text, warnings and omitted refs are capped. READ.
- A source with unavailable data is reported as PARTIAL with PARTITION_UNAVAILABLE. READ.
- CLI, web and MCP go through one facade and handler for search, read and context. Web has no trace view (decided). READ.
- The query deadline cap is off by default. READ.

## NOT_RUN and harness limits

- Not run: full test suite, a really full disk, real power cut, real drive move, upgrade from real old data folders, restore into a new folder (the command is refused, see M1), backup with a running worker (same reason), months-long growth, a real model or agent host.
- System Python was used, not the project's 3.12 venv (denied). `repro/conftest.py` adds venv site-packages and an `is_reserved` shim.
- The private-folder ACL check is stubbed in `conftest.py`, because workspace folders fail it. Set `AUDIT_PRIVATE_ROOT` to a private folder to use the real check.
- The MCP test stubs the pywin32 modules when they cannot load. The server ran over in-memory streams, not a stdio process.
