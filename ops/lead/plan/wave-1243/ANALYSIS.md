# Wave 1243 analysis

Base: `dev` = `bc6b723` (every predecessor merged, also `semantic-cli`); the lane branches from it. `capture-truth`, `source-remove`, `CLAIM`, SURFACE, PYRANGE, `semantic-service`, `search-index-ranked` and `semantic-cli` are merged. Paths are under `src/cognia/` unless they start with `tests/`. Code is cited by function name; line numbers move.

## Path of a request

1. `mcp/stdio.py` builds the tool list: description, grant text, `_DATA_NOTE` with a `tools` allow-list; `_input_schema` narrows the served values. With `tools=None` the contract schemas are served as they are.
2. `stdio.call_tool` fills an omitted or null read deadline before `LocalEvidence.execute`; any exception from there becomes MCP `INTERNAL_ERROR`.
3. `LocalEvidence.execute` binds the identity (`snapshot="latest"`), extracts the scopes safely, builds the current-generation resolver (`resolve_pin`: the current generation or `latest`, else `None`) and a `Facade`.
4. `Facade.execute` maps exceptions to envelopes; `_failure` makes the default text from the code name. Clause order: `Refused`, `NamespaceBusy` (`UNAVAILABLE`, `BUSY_TEXT`), `NotFound`, `PermissionError`, `IdempotencyConflict`, `TimeoutError`, `ValueError`, `_Rejection`.
5. `Facade._execute`: `snapshot = identity.snapshot`; `guard.forward`; cursor (`_resume`); policy epoch; pin (`_resolve_pin`); dispatch; `redact_json`; result checks (`guard.validate_result`, `_authorize_result`); cursor issue.
6. `guard.forward`, in this order: request validation, fan-out and deadline caps, content bytes, expiry, then `_authorize`: the request snapshot must equal the identity snapshot, namespace and scopes must be granted.
7. `LocalEvidence._capture`: `ingest.qualify_import_root`, `open_namespace`, `ingest.capture_registered_file`, receipts and `LeaseStore`, `EvidenceWorkflow` with the batch dispatcher (`ingest.prepare_capture`), `qualified_capture_store` around prepare and `publish_capture`, then `_embed_captured`.

The CLI maps `kb search --mode meaning` to the facade's search, so it gets the facade's texts. `kb embed` and `kb remove` have their own handlers.

## Causes

| Finding | Cause |
|---|---|
| M2 | `storage/publish.py::qualified_capture_store` turns every `OSError`, also one raised by the body, into `NotFound`; the publish runs inside it. `storage/namespace.py::open_namespace` does the same while opening. SQLite errors are not `OSError`; they pass `Facade.execute` and reach the CLI catch-all in `cli/evidence.py::run` (`PERMANENT_FAILURE`) |
| M2, reads | A full disk or EIO on a source or import-root read is `NOT_FOUND` today, from `application/ingest.py::qualify_import_root` (root and marker), `capture_registered_file` (source preflight), `storage/registered_roots.py::RegisteredRoots.read` (bytes of marker and source) and `storage/publish.py::Publisher._root` (the publication-side marker read, after the ingest checks passed) |
| M2, receipts | `runtime/dispatch.py::_run_batches` swallows an `OSError` from `_persist` of a batch (`continue`) and of the completion marker (`return False`); `dispatch_next` swallows `sqlite3.OperationalError`. `read_completed` then raises `BlockingIOError("Evidence batches incomplete")`, so a full disk looks like unfinished work |
| M2, retry | `namespace._record` writes a new binding in place. A write that stops part-way leaves a file of fewer than 32 bytes; `_digest` refuses it for good, so the retry after freeing space is `NOT_FOUND` |
| M3 | The identity says `latest`, so the guard refuses the id the server itself returned (`DENIED`) |
| M4 | `ContractViolation` is re-raised by `_execute` without its path; `DENIED`, `TIMEOUT`, `BUDGET_EXHAUSTED` and `SNAPSHOT_EXPIRED` carry only the code name |
| L5 | `application/redact.py::redact_json` replaces silently |

## Callers a change reaches

| Changed | Callers and effect |
|---|---|
| `LocalEvidence.search_modes` (new), `_input_schema`, `_grant` | `_search` and `mcp/stdio.py::serve`; the CLI builds its own request and only meets `_search`. Fakes without the property keep today's list |
| `Facade.execute` | `LocalEvidence.execute`, `application/sdk.py`, `web/knowledge.py`; built directly in `tests/application/test_facade.py`, `test_policy_config.py` |
| `qualified_capture_store` | `LocalEvidence._capture`, `ingest.capture_registered_file` |
| `qualify_import_root` | `LocalEvidence._capture`, `LocalEvidence.unpublish`, `capture_registered_file`, `application/installcheck.py` (catches `OSError`, answer unchanged) |
| `open_namespace` | `LocalEvidence._capture`, `LocalEvidence.unpublish`, `application/wiring.py::build_service` |
| `Publisher._root` | publish and remove. In a remove a storage fault now leaves as `OSError` |
| `LocalEvidence.unpublish` | CLI `_remove` maps its errors outside the facade: an `OSError` is `UNAVAILABLE` "Remove could not finish. Run it again." Today the same fault is `NOT_FOUND` "Source not found." So `kb remove` gets better with no edit there. A SQLite disk-full error still reaches `run`'s catch-all (limit, recorded as a follow-up) |
| CLI `_reindex` | collects the error code of each capture: `UNAVAILABLE` instead of `NOT_FOUND` for a storage fault |
| CLI `_embed` | uses none of the changed functions |
| `RegisteredRoots.read` | `ingest`, `publish.read_pinned` (no caller in `src`: raises on a storage fault instead of returning `None`) |
| `BatchDispatcher.dispatch_next` | `ingest.prepare_capture` only; its `finally` still discards finished preparations |
| `namespace._record` | `_claim` (forward and reverse binding), `open_namespace` (`.capture-import` intent) |
| `wiring.storage_error` | `build_service` twice; `cli/main.py` and `web/app.py`, both with a `NotFound` only, so unchanged |

`build_service` provisions the data root and `lab/` in its first `try` (`except (NotFound, OSError)`) and claims `lab2:` in its second, which re-raises `NamespaceBusy` first. `web/knowledge.py` sends `identity.snapshot` (`latest`), so P1 does not change it.

## Existing tests checked against the change

One needs an edit: the `memory_startup` fixture of `tests/storage/test_namespace.py` keeps files in a dictionary, so it must also replace `namespace.replace` with a move inside that dictionary. No assertion changes. The others stay green:

| Test | Why |
|---|---|
| `tests/storage/test_namespace.py` `test_imp7_memory_binding_exit` | interrupts after a completed `_record`; the order forward, reverse is kept |
| same file, the tests that wrap `_record` with a `Mock` | they check the first argument, which stays the final path |
| same file, `OSError("probe")` from `_build_owned_service` | no storage fault, so the widened `try` re-raises it |
| same file, the list of `sqlite3.connect` sites | the wave adds none |
| `tests/kb_user/test_one_folder.py` | reads the final `.namespace.binding`; same bytes |
| `tests/storage/test_carry_counts.py`, `test_catalogue.py` | count `publish._file` calls of the publisher, not of `_record` |
| `tests/runtime/test_dispatch.py` | `test_mfx32_join` has worker failures only; `test_dispatch_recovers_after_lease_store_error` raises `OperationalError("database is locked")`, unclassified, still swallowed |
| `tests/application/test_facade.py`, `test_guard.py`, `test_policy_config.py` | identity snapshot equals the request snapshot; guard unchanged; `prepare_data_root` fails there with other errors |
| `tests/application/test_served.py`, `tests/mcp/test_stdio_grants.py` | their services have no semantic configuration: `hybrid` stays refused and unlisted |
| `tests/application/test_evidence.py`, `tests/storage/test_registered_roots.py` | their read failures are not storage faults; the injected crash is a `RuntimeError` |
| `tests/application/test_ingest.py` "synthetic batch failure" | a `BlockingIOError` raised and asserted below the facade |
| `tests/application/test_qw2_wiring.py` | its `ENOSPC` is in a lab install job |
| `STORAGE_UNAVAILABLE` tests (`tests/cli/test_first_run.py`, `tests/web/test_first_run.py`) | non-disk causes, today's text |
| `tests/mcp/test_stdio*.py`, `tests/application/test_semantic_search.py`, `tests/cli/test_kb_semantic.py` | assert codes, not default texts, for facade failures |
| `tests/qualification/test_g1.py` | forbids lower layers to import `application` and the surfaces; `runtime` importing `storage` is allowed |

This is from reading; no test was run.

## Facts that bound the design

- `NotFound` is a `LookupError`, not an `OSError`; `NamespaceBusy` and `Refused` are not touched by the `OSError` rules.
- A worker exception is caught in `_run_batches` before persistence, by its own clause. An `OSError` a worker raises is therefore never taken for a storage fault.
- There is no dead end after repeated failures, although `_MAX_ATTEMPTS` is 3: each capture request builds its own `LeaseStore` (a new epoch), `recover()` adopts older rows with 0 attempts, and `claim()` restarts older `deadline` and `exhausted` rows. One request makes one `dispatch_next()`.
- `capture_registered_file` also opens a store in the import root, so the full drive can be that one.
- `_embed_missing` puts storage errors into its report; the capture stays `ACCEPTED` (limit: that is an embedding report, not a capture failure).
- A wrong clock never gets past admission: beyond the cap it is `BUDGET_EXHAUSTED`, in the past it is `TIMEOUT`. Hence the server time in both texts. MCP read tools can also leave `deadline_at` out.
- Warnings: the contract allows 100 and has 16 codes, so a full list always repeats a code. `LocalEvidence` can fill the list with one entry per source (`SOURCE_FILE_MISSING`, `PARTITION_UNAVAILABLE`, `CHANNEL_UNAVAILABLE`).
- The evidence service issues no search cursor.
