# Wave 1243 plan: one lane

Base: `dev` = `bc6b723` (every predecessor merged, also `semantic-cli`); the lane branches from it. Already merged and only used here: `source-remove`, `CLAIM`, SURFACE, PYRANGE, `semantic-service`, `search-index-ranked`, `semantic-cli`. Paths are relative to `cognia/`; code is cited by function name. No test was run by the author; "today" results come from reading the source.

| Lane | Scope | Start | Review |
|---|---|---|---|
| L1 ANSWERS | S1-S4, P1-P7, A2, A4, A5, A6, A7, L5 | when `semantic-cli` is merged and handed over, and this package scores 91 or more | R=2 |

## Files shared with later lanes (wave 1241)

L1 is merged and handed over first; each later lane branches from the `dev` that holds it.

| File | This lane | Later lane | Order |
|---|---|---|---|
| `src/cognia/application/facade.py` | `execute`, `_execute`, `_failure`, texts | `BACKUP` (lists the file), `FOLDER` (`BUSY_TEXT`; consumes `STORAGE_TEXT`) | L1, `ROOTS`, then `FOLDER` and `BACKUP` |
| `src/cognia/application/wiring.py` | `build_service`, `storage_error` | `ROOTS`: `build_service` | L1, then `ROOTS` |
| `src/cognia/storage/namespace.py` | `open_namespace`, `_claim`, `_record` | `BACKUP`: rebind of a namespace | L1, then `BACKUP` |
| `src/cognia/application/evidence.py` | `search_modes`, one condition in `_search` | `FOLDER`: the ingest path | L1, then `FOLDER` |

Nothing here edits `cli/evidence.py`, `application/guard.py` or `src/cognia/contracts/`.

## ANSWERS — lane L1: errors, snapshots and full disk

| Item | Content |
|---|---|
| Owned | `src/cognia/application/facade.py`, `src/cognia/application/request_fields.py`, `src/cognia/application/wiring.py`, `src/cognia/application/redact.py`, `src/cognia/application/ingest.py`, `src/cognia/application/evidence.py`, `src/cognia/mcp/stdio.py`, `src/cognia/storage/publish.py`, `src/cognia/storage/namespace.py`, `src/cognia/storage/faults.py`, `src/cognia/storage/registered_roots.py`, `src/cognia/runtime/dispatch.py`, `tests/application/test_storage_full.py`, `tests/application/test_agent_answers.py`, `tests/mcp/test_stdio_agent.py`, `tests/runtime/test_dispatch.py`, `tests/storage/test_namespace.py` |
| New files | `request_fields.py`, `faults.py`, `test_storage_full.py`, `test_agent_answers.py`, `test_stdio_agent.py` |
| Depends on | `search-index-ranked`, `semantic-cli` merged |
| Test setup | `lab`, `request`, `GAMMA` from `tests/application/test_evidence_read.py`; `entry` from `tests/application/test_evidence_config.py`; fixtures `publication_root`, `_publication_run` from `tests/storage/conftest.py`; `_Service`, `_Policy` from `tests/application/test_facade.py`; `SemanticConfiguration`, `_provision`, `_invoker`, `capture`, `FOOD`, `PARAPHRASE` from `tests/application/test_semantic_search.py` (A7); the memory-stream harness of `tests/mcp/test_stdio_grants.py`. `lab.ingest` asserts success, so a failing capture calls `main(...)` itself and reads `error.code` and the text from the JSON on stdout |
| Order of work | reds of a table, then its code: storage, answers, MCP. Each red is seen to fail for the stated reason first |

### Storage tests (`tests/application/test_storage_full.py`)

"Retry" always means: remove the fault, send the same request with the same idempotency key, expect `ACCEPTED`.

| Red | Steps | Today | Expected |
|---|---|---|---|
| repro port (`_pkg/plan/audit-1225/repro/test_m_disk_full.py`, `file-write` and `sqlite-write`) | patch `publish._sync_stage`; capture; retry | `NOT_FOUND` (`OSError`), `PERMANENT_FAILURE` (SQLite) | `UNAVAILABLE`, `retryable`, `STORAGE_FULL_TEXT`; retry |
| S1 table | same patch; `ENOSPC`, `EDQUOT` (skip if `errno` has none), an `OSError` with `winerror` set to 39 and 112, `EIO`, SQLite errors with `sqlite_errorcode` set to 13, 10 and 778 | `NOT_FOUND` / `PERMANENT_FAILURE` | `UNAVAILABLE`, the text of the row |
| real SQLite full | wrap `SQLiteCaptureStore._standalone` so the connection gets `PRAGMA max_page_count` = its current `page_count`; capture a 200 KB text file (raw bytes are stored in `capture.sqlite`) | `PERMANENT_FAILURE` | `UNAVAILABLE`, `STORAGE_FULL_TEXT`; retry |
| read faults (`EIO`, `ENOSPC`) | (a) `ingest._check_component` raises for every path; (b) it raises only for the source file's name; (c) `Path.open` (Windows) or `registered_roots._read_posix` raises for `.cognia-root`, then for the source file, other names passed through | `NOT_FOUND` | `UNAVAILABLE`, the text of the row; retry |
| publication-side marker | the ingest checks pass; `EIO` on the read of `.cognia-root` made by `Publisher._root` | `NOT_FOUND` | `UNAVAILABLE`, `STORAGE_TEXT`; retry |
| receipts | `runtime.dispatch._persist` raises `ENOSPC`, then `EIO`, for the first batch receipt; the same for the completion marker | not the storage text | `UNAVAILABLE`, the matching storage text; retry |
| receipts, repeated | the `ENOSPC` batch fault in 4 captures in a row (more than `_MAX_ATTEMPTS`), then retry | not the storage text | 4 times the storage text, then `ACCEPTED` |
| S2 | an evidence worker raises an ordinary exception; separately `_sync_stage` raises `BlockingIOError` | `NOT_FOUND` | `UNAVAILABLE`, `UNFINISHED_TEXT`; retry |
| binding retry | first capture into a new namespace. Wrap `publish._file` so that for one binding path the stream writes 7 bytes and then raises `ENOSPC`; once for the forward record (`<key>.binding`), once for the reverse record (`.namespace.binding`). Match the final and the staged name | the retry is `NOT_FOUND`: the torn record is refused | `UNAVAILABLE`, `STORAGE_FULL_TEXT`; retry; no `.new` file left |
| S4 `prepare_data_root` | patch `namespace._provision` to raise `ENOSPC`; `build_service(publication_root / "data")`, `COGNIA_SERVICE_CONFIG` naming a missing file; then without the fault | `LabError`, `retryable=False`, "Private storage is unavailable." | `retryable=True`, S1 text; the second start succeeds |
| S4 `open_namespace` | patch `namespace._claim`, registry monkeypatched | same | same |
| S4 service build | patch `wiring._build_owned_service` to raise `ENOSPC` | raw `OSError` | same |

Controls: `PermissionError` in `_sync_stage`, and at each read-fault point, is `NOT_FOUND`; `OperationalError("no such table: x")` there is `PERMANENT_FAILURE`; the same from `_claim` leaves `build_service` as itself; `publish._qualified_path` raising `OSError("probe")` on entry to `qualified_capture_store` is still `NotFound` (S3); `OSError("probe")` from `_build_owned_service` escapes unchanged; a busy namespace is still `UNAVAILABLE` with `BUSY_TEXT`, at capture and at start; an existing binding with other content is still refused.

`tests/runtime/test_dispatch.py` (added): with `_dispatcher`, a classified fault in the module function `_persist` leaves `dispatch_next` as the same exception, the lease is finished and a later `dispatch_next` completes the job; an `OSError` without a storage code there is retried as today; a worker that raises `OSError(ENOSPC)` is an ordinary failed batch.

`tests/storage/test_namespace.py`: harness edit only. The `memory_startup` fixture also sets `namespace.replace` to a move inside its `files` dictionary. No assertion changes.

### Answer tests (`tests/application/test_agent_answers.py`)

| Red | Steps | Today | Expected |
|---|---|---|---|
| P2 | search; `lab.ingest` a third file; `read` with the old id | `DENIED` | `SNAPSHOT_EXPIRED` |
| P3 | a valid `search` request for snapshot `M1`; `_Service` facade, identity built in the test with snapshot `latest`; `facade.execute` | `DENIED`, `pin_lookups == []` | `OK`, `pin_lookups == ["M1"]` |
| P5 rewrite | search `orchard`, keep id and ref; rewrite `beta.md` without "orchard" and ingest it through `main(...)` with a new idempotency key (`lab.ingest` reuses the file name: `CONFLICT`); read the ref with the old id; read it under `latest`; search `orchard` | old id: `DENIED` | `SNAPSHOT_EXPIRED`; `NOT_FOUND`; no hit |
| P5 remove | the same, but instead of the rewrite `main([... "kb", "--namespace", "notes", "remove", "--root-id", "documents", "--relative-path", "beta.md"]) == 0` | old id: `DENIED` | the same |
| P6 | config with scopes `local` and `research`; capture one source under `local` and another under `research`; record both refs and the generation after both; reopen with `entry(..., scopes=["research"])`. With that generation: read the research ref; read the local ref under `scope_ids ["research"]`; send a request naming `["local"]` | `DENIED` for all three | `OK`; `NOT_FOUND`; `DENIED` |
| P7 | `_Service` facade, identity `latest`; `capabilities` naming `M1` with granted scopes | `DENIED` | `INVALID_REQUEST`, the exact text of `DESIGN.md` §2, no pin lookup |
| A2 | request without `budget` | "Invalid request." | text holds `budget` |
| A4 | namespace `default` | "Denied." | the fixed text of `DESIGN.md` §3 |
| A5 | force `SNAPSHOT_EXPIRED`, `TIMEOUT`, `BUDGET_EXHAUSTED`; `SNAPSHOT_EXPIRED` also on the `_Service` facade with identity and request `M1` and `pins["M1"]` deleted | the code name as text | texts of §3; the pinned case gets the pinned text |
| L5 | ingest `GAMMA`; `read` | warnings `EVIDENCE_ONLY` only | `REDACTED` with count 1, no secret |
| L5 full list | a service result with a secret, 99 `SOURCE_FILE_MISSING` entries with refs and one `CHANNEL_UNAVAILABLE` | no `REDACTED` | at most 100 entries, result valid; one `REDACTED`, first; one `SOURCE_FILE_MISSING` that says 99 sources; `CHANNEL_UNAVAILABLE` kept |

Controls:

- P3 with a revoked actor and with a foreign scope: `DENIED`, `pin_lookups == []`.
- P4: pinned identity with another snapshot is `DENIED`, as are `capture` and `status` naming the current id under a `latest` identity, and `latest` under a pinned one.
- P7: the same named snapshot with a foreign scope, an unknown scope and a foreign namespace gives three byte-equal `DENIED` errors; `capabilities` with `latest` is `OK`; an invalid envelope with a named snapshot gets its field path.
- A2: a marker value and a marker key are not in the `INVALID_REQUEST` text.
- A4: foreign and unknown scope give byte-equal errors.
- L5: an already redacted text counts 0; a full list with no repeated `ref` code keeps every code.

### MCP tests (`tests/mcp/test_stdio_agent.py`)

They use the memory-stream session of `test_stdio_grants.py` (`_served`, `_listed`, `_from_description`) over `lab` with `tools=stdio.READ_TOOLS`. The valid envelope is built from `tools/list`; the search word is `lantern`. The repro file `test_m_mcp_agent.py` gives the intent only: at this base the grants are already in the descriptions.

| Test | Steps | Today | Expected |
|---|---|---|---|
| control | send the built envelope | `OK` with a hit | the same |
| P1 | search; `trace`, `read` and `context` with the returned snapshot id | `DENIED` | `OK` |
| A4 | change only the namespace | code name as text | the exact A4 text |
| A2 | omit `budget` | "Invalid request." | text holds `budget` |
| A6 | write `[slo]` `query_hard_deadline_ms = 5000` before the service is reopened; assert `deadline_ms == 5000`; serve the reopened service. Send `deadline_at` = now + 30 days, then now - 30 days (no literal date) | `BUDGET_EXHAUSTED`, then `TIMEOUT`, both with the code name as text | the same codes; from each text parse "Server time is T" and "at most N ms", resend at once with T + N: `OK` with a hit |
| A7 configured | service over `SemanticConfiguration` with the source `FOOD` captured; list the tools, then `kb_search` with `PARAPHRASE` and `mode` = the last value of the listed enum | the enum is `exact`, `lexical`; no `hybrid` in the description | the enum is `exact`, `lexical`, `hybrid`; the description holds the clause; the call gives `OK` with a hit whose channel is `dense`; listing alone never calls the model opener |
| A7 not configured (control) | the same over `lab` | enum `exact`, `lexical`; no `hybrid` in the description | the same |

### Run

Focused test, from PowerShell (`$wt` = absolute worktree path):

```powershell
$env:PYTHONPATH = "$wt/src"
$t = 'application/test_storage_full.py','application/test_agent_answers.py','mcp/test_stdio_agent.py','mcp/test_stdio_grants.py','runtime/test_dispatch.py','application/test_facade.py','application/test_evidence.py','application/test_evidence_read.py','application/test_capture_truth.py','application/test_policy_config.py','application/test_ingest.py','application/test_ingest_reasons.py','application/test_installcheck.py','application/test_source_remove.py','application/test_semantic_search.py','application/test_served.py','kb_user/test_kb_remove.py','kb_user/test_one_folder.py','storage/test_registered_roots.py','storage/test_namespace.py','storage/test_publish.py','cli/test_first_run.py','cli/test_kb_semantic.py','web/test_first_run.py','qualification/test_g1.py' | ForEach-Object { "$wt/tests/$_" }
& D:/Engram2/workspace/cognia/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider -m "not live" --rootdir $wt $t
```

| Item | Content |
|---|---|
| Size | M, about 600 lines with tests |
| Rollback | revert the commit; no data or format change |

## Decisions (made by the lead; the owner may change them)

| Id | Question | Decision |
|---|---|---|
| D2 | Serve retained older snapshots? | no: only the current one; an older id is `SNAPSHOT_EXPIRED` |
| D5 | Wave 1241 `DESIGN.md` §0 reports a full disk in backup commands as `PERMANENT_FAILURE`, and its folder add stops only on busy | after L1: backup uses `UNAVAILABLE` with the storage texts; folder add also stops on them. Wave 1241 owns both edits and is refreshed after L1 |
| D6 | Dispatcher keeps the storage fault, or a capture always says "unfinished"? | keeps it: the user must learn that the disk is full |

Follow-up, not in this lane: a SQLite disk-full error in `kb remove` and `kb embed` ends in the CLI catch-all.

## Open points of score 4 (77 of 100, 2026-12-23, on `bc6b723`)

Close all of them before the next score, then replace this section by the `Ready` line. Points 1 to 3 are a digest: work out the exact text from the source. Points 4 to 10 carry the scorer's fix. Of the ten earlier deductions seven are closed; still open are the grant for fan-out in the MCP test set-up (point 3), distinct notices that share `CHANNEL_UNAVAILABLE` (point 6) and the pin lookups of P3 (point 7). The raw reply is only on the lead's PC.

1. **-4 Design, storage classification and start-up (S1-S4).** `_qualify` hides an `EIO`; Windows error 1117 (device I/O) is not classified; `_windows_handle_path` drops the native error number; the configuration read in `build_service` is not covered.
2. **-3 Design, receipts.** `_finish_attempt` swallows an `OperationalError` from `LeaseStore.retry`; a lease error can replace the storage fault that caused it; the test must advance the retry backoff.
3. **-3 Plan, MCP tests.** Use `query_hard_deadline_ms=5000` and `query_fanout_cap=8` in the grants; use `NOTES[:1]` instead of `FOOD`; add a lexical no-hit control, a spy on the opener and the control with an omitted deadline; keep the unfiltered listing.
4. **-3 Analysis, request path.** Add with file and line: `mcp/stdio.py` builds the schema (`_input_schema`, special cases for capture and staging) and calls the bound facade; `application/evidence.py` binds the principal and the current-generation resolver; `application/facade.py` admits through `application/guard.py`, resolves the pin and calls `application/dispatch.py`, which repeats the admission and validates the raw result; the facade redacts, validates the public result, checks raw references and rechecks the live pin and epoch for search and trace. `Publisher._root` also serves `current`, `pin`, embedding and diagnostics. State the added cost: one more request validation for named capabilities or an invalid envelope, one pass over the result and at most 100 warnings, one staged write and replacement per new binding; the first claim's registry scan grows with the number of bindings.
5. **-2 Requirements S1, S4, P3, P6.** S1: after the fault is cleared, resend the same arguments and idempotency key with a fresh admissible deadline and expect `ACCEPTED`. S4: at start-up keep `NamespaceBusy` from `build_service` with the existing `BUSY` message; during capture keep `UNAVAILABLE` with `BUSY_TEXT`. P3, P6: a named snapshot uses the same policy and epoch as `latest`; a denied actor or scope never reaches pin resolution; for P6 reopen the service with the changed grants and prove that retained data is readable and revoked data is not, at the same generation.
6. **-2 Design section 6 and Plan L5, full warning list.** Count changed substitutions with the traversal of `redact_json`. Before the single `REDACTED` warning goes in, merge entries with the same code and the same redacted message (no message is a group of its own). If none can be merged, combine the entries of one repeated code into a summary with `ref: null`. Keep both the lexical-fallback explanation and the `kb embed` action. Bounds stay 512 characters and 100 entries. Test a full list with both null-ref `CHANNEL_UNAVAILABLE` notices, a group without `safe_message` and a redaction.
7. **-2 Plan, answer tests.** P3: `_Service.new_facade()`, test identity set to `latest`, `search` vector with `snapshot="M1"`: `OK` and `pin_lookups == ["M1", "M1"]` (the facade checks the live pin again); fresh spies for the revoked actor and the foreign scope: no lookup, no dispatch. P7: give `_Service.result` the valid capabilities vector for the `latest` control; the named request gives the field error with no lookup and no dispatch. A5: fixed clock, valid capped search, deadlines before now and beyond the cap; handler budget text by a smaller `budget.max_bytes` on a valid read; remove `M1` from `_Service.pins` for the pinned expiry, use P2 for the `latest` text.
8. **-2 Plan, storage tests.** `lab` has already created both bindings, so it cannot show a first-write failure. For each binding case make fresh `service`, `documents` and `registry` folders under `publication_root`, write the root marker and the service TOML, and redirect `namespace._REGISTRY` before any capture; run the first capture through `main` with the short write at the forward or the reverse record. For every S4 row: fresh private data path, registry under `publication_root`, a chosen absent TOML outside the data path; close the returned service. Capture busy is `UNAVAILABLE` with `BUSY_TEXT`; start-up busy is `NamespaceBusy` with the `BUSY` mapping.
9. **-1 Design section 3, field paths.** Build paths from `ValidationError.absolute_path` and the verified schema. `required`: compare `validator_value` with the keys present. `oneOf` and `anyOf`: use the child errors in `ValidationError.context` when the given fields identify one branch, else name the containing field. Additional properties: the parent and `(unknown field)`. At most five sorted, distinct paths. Test a capture with `root_id` but no `relative_path`; marker keys and values never appear.
10. **-1 Plan, start and shared files.** No predecessor is pending. ROOTS follows ANSWERS on `application/wiring.py::build_service` (and on `publish._qualify` or the facade if it gets edits there). BACKUP follows on `storage/namespace.py`, the facade mapping and `tests/storage/test_namespace.py`. FOLDER edits `application/evidence.py::published_revisions`; its storage handling comes after ANSWERS. D5: `STORAGE_FULL_TEXT` and `STORAGE_TEXT` in BACKUP and FOLDER, `BUSY_TEXT` stays for FOLDER.
