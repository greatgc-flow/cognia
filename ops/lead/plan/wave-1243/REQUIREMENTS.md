# Wave 1243 requirements: act on what the product answers

Base: `dev` = `bc6b723` (every predecessor merged, also `semantic-cli`); the lane branches from it. Findings: `_pkg/plan/audit-1225/REPORT.md` M2, M3, M4 (texts), L5. Already merged and only used here: A1, A3, L2, L3 and the server-filled deadline (SURFACE), L6 (PYRANGE). H1 and M1 belong to wave 1241.
Test levels: U = unit, I = in-process over the real local service (`lab` fixture) or the real MCP server over memory streams.

| Id | Requirement | Acceptance rule | Level |
|---|---|---|---|
| S1 | A full disk or I/O error during capture is told as a storage problem (M2) | The faults of the S1 table below, raised while storing or while reading the source file or import root, give `UNAVAILABLE`, `retryable=true` and the text of their row. After the fault is gone the same request with the same key is `ACCEPTED`. This holds for a fault in the publish stage, in a receipt of the batch dispatcher, at the publication-side marker read and while a namespace binding is written; also after more than 3 failures in a row | U, I |
| S2 | Incomplete evidence batches are retryable, not "Not found." | A receipt that is incomplete without a classified storage fault (an ordinary worker failure) gives `UNAVAILABLE`, `UNFINISHED_TEXT`. With a classified fault the S1 text of that fault is used | U, I |
| S3 | Permission and path refusals do not change | `PermissionError` or `FileNotFoundError` during publish or a source or root read is still `NOT_FOUND` or today's refusal; a failure to qualify a path (before the store is open) that is not a full disk or I/O error is still `NOT_FOUND`; SQLite `no such table` is still `PERMANENT_FAILURE` on the CLI | U, I |
| S4 | Startup on a full disk says so | A full disk or I/O error in `prepare_data_root`, in `open_namespace` or while the service is built gives `LabError` `STORAGE_UNAVAILABLE`, `retryable=True`, the S1 text; other causes keep today's text. `NamespaceBusy` keeps its branch and `BUSY_TEXT`. After the fault is gone the same start succeeds | U |
| P1 | A snapshot from an answer works (M3) | Identity `latest`: `read` with the `snapshot` of a `search` is `OK` and pinned to it | I |
| P2 | An old snapshot expires | After a new source is published, the old id gives `SNAPSHOT_EXPIRED` | I |
| P3 | Today's grants decide for a named snapshot | A scope no longer granted, or a revoked actor, gives `DENIED` with a named snapshot, and no pin is resolved for the scope case | U |
| P4 | A pinned identity stays pinned | Another snapshot, or `latest`, gives `DENIED` (unchanged); `status` and writes under a `latest` identity still accept only `latest` | U |
| P5 | Removed or replaced content never comes back through an old id | After a source is rewritten and ingested again, and after `unpublish` (wave 1237 `source-remove`): the old id gives `SNAPSHOT_EXPIRED`; the old `ref` under `latest` gives `NOT_FOUND`; a search under `latest` does not return the old text | I |
| P6 | A removed scope never comes back through an old id | Real service reopened without the scope: that scope with the old id gives `DENIED`; a still-granted scope with the old id and the old `ref` gives `NOT_FOUND` | I |
| P7 | `capabilities` says which snapshot it takes | Under a `latest` identity a valid named snapshot gives `INVALID_REQUEST` whose text says `latest` only, but only to a request that is granted; with a foreign scope, an unknown scope or a foreign namespace it gives the same `DENIED` bytes as any other refusal | U |
| A2 | `INVALID_REQUEST` names the field | Applies to CKS request-validation failures in `Facade.execute`. Text holds the failing path (`budget`, `payload.mode`); never a value, never an unknown key name | U |
| A4 | `DENIED` says what to change without saying what exists | One fixed text for every `DENIED` response emitted by `Facade.execute`; a foreign existing scope and a scope that exists nowhere give byte-equal errors | U |
| A5 | Other errors say what to change | `SNAPSHOT_EXPIRED` (one text for a `latest` identity, one for a pinned one), `TIMEOUT` and `BUDGET_EXHAUSTED` carry the texts of `DESIGN.md` §3; the last two, at admission, carry the server time and the configured limits | U, I |
| A6 | A wrong clock is not a dead end | An agent with a deadline cap and a wrong clock reaches `OK`: from the error alone (server time and window), and on MCP read tools also by leaving `deadline_at` out | I |
| A7 | An agent can find the search by meaning | With an allow-list of tools: when the service has a semantic configuration, the tool list offers `payload.mode` `hybrid` and the description of `kb_search` says in one clause what it adds; without one, schema and description are as today. The service answers exactly the modes that it offers | I |
| L5 | A redaction is announced | A result with replaced secret-like values has one `REDACTED` warning with the count and no secret text; none otherwise. It fits the limit of 100 warnings without losing the notice of any other warning code | U, I |

## S1 faults

| Fault | How it arrives | Text |
|---|---|---|
| no space | `OSError` `errno` `ENOSPC` | `STORAGE_FULL_TEXT` |
| over quota | `OSError` `errno` `EDQUOT` | `STORAGE_FULL_TEXT` |
| Windows disk full | `OSError` `winerror` 39 or 112 | `STORAGE_FULL_TEXT` |
| SQLite full | `sqlite3.OperationalError`, primary code 13 (`SQLITE_FULL`) | `STORAGE_FULL_TEXT` |
| I/O error | `OSError` `errno` `EIO` | `STORAGE_TEXT` |
| SQLite I/O error | `sqlite3.OperationalError`, primary code 10 (`SQLITE_IOERR`) | `STORAGE_TEXT` |

Any other `OSError` that reaches the facade (not permission, timeout or blocked) is also `UNAVAILABLE` with `STORAGE_TEXT`, which claims no write and no full disk.

## What must not change
- `contracts/cks/v1` and `src/cognia/contracts/` (the `REDACTED` code is already committed; this wave proposes nothing else).
- `application/guard.py`.
- The evidence resolver serves only the current generation or `latest`.
- `NOT_FOUND` and `Refused` texts and codes; path qualification (`_qualify`, `_walk`); source and import-root read errors other than the S1 faults.
- Cursor binding to actor, query, scopes, snapshot and policy epoch.
- With `tools=None`: the MCP tool set, schemas, argument preprocessing and admission rules. Requests that reach `Facade.execute` get the new error texts there too.
- Transport-level refusals of the MCP server and CLI-specific refusals (`kb remove`, `kb embed`, `kb reindex`), except the codes named in `DESIGN.md` §1.
- Verification of existing namespace bindings: a binding that does not match is refused as today.
- No new error code. No storage format or migration change (a binding file still holds the same 32 bytes).
