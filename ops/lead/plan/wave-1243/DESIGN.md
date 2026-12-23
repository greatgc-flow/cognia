# Wave 1243 design

Base: `dev` = `bc6b723` (every predecessor merged, also `semantic-cli`); the lane branches from it. Source paths are under `src/cognia/`; code is cited by function name.

## 1. Storage faults are told as storage faults (S1–S4)

One classifier in a new `storage/faults.py`, used by every place below (`publish.py` imports `registered_roots.py`, so it cannot live in `publish.py`). It imports only the standard library. `runtime/dispatch.py` uses it too: the first `runtime` import from `storage`, which no layering rule forbids and which cannot form a cycle:

```python
_FULL_ERRNOS = {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}

def storage_fault(exc: BaseException) -> str | None:   # "full", "io" or None
    if isinstance(exc, OSError):
        if exc.errno in _FULL_ERRNOS or getattr(exc, "winerror", None) in (39, 112):
            return "full"
        return "io" if exc.errno == errno.EIO else None
    if isinstance(exc, sqlite3.OperationalError):
        code = getattr(exc, "sqlite_errorcode", None)
        if code is None:
            return {"database or disk is full": "full", "disk I/O error": "io"}.get(str(exc))
        return {13: "full", 10: "io"}.get(code & 0xFF)
    return None
```

| Place | Today | New |
|---|---|---|
| `qualified_capture_store` (`storage/publish.py`) | every `OSError`, also from the body, is `NotFound` | set `entered = True` just before `yield`. `NotFound` if the error is `PermissionError`, `FileNotFoundError` or `NotADirectoryError`, or (`not entered` and `storage_fault` is `None`); else re-raise |
| `open_namespace` (`storage/namespace.py`) | `OSError` → `NotFound` | first `if storage_fault(exc) is not None: raise` |
| `qualify_import_root`, `capture_registered_file` (`application/ingest.py`) | `OSError` → `NotFound` | the same first line; every other error as today |
| `RegisteredRoots.read` (`storage/registered_roots.py`) | `OSError` → `NotFound`, so the handlers above never see a failed read of the bytes | the same first line |
| `Publisher._root` (`storage/publish.py`) | `OSError` from opening or reading `.cognia-root` → `NotFound` | the same first line. Path, permission and marker-content refusals stay |
| `_run_batches`, `dispatch_next` (`runtime/dispatch.py`) | a failed receipt write is swallowed and retried later | see "Receipts" |
| `_record`, `_claim` (`storage/namespace.py`) | a new binding is written in place | see "Bindings" |
| `Facade.execute` (`application/facade.py`) | no `OSError` or SQLite clause | the clauses below |
| `build_service`, `storage_error` (`application/wiring.py`) | see below | see below |

New facade clauses, after `PermissionError` and `TimeoutError` (both are `OSError` subclasses). The `NamespaceBusy` clause and `BUSY_TEXT` stay where they are:

```python
except BlockingIOError:
    return _failure(request, "UNAVAILABLE", UNFINISHED_TEXT)
except OSError as exc:
    return _failure(request, "UNAVAILABLE", storage_text(storage_fault(exc)))
except sqlite3.OperationalError as exc:
    if storage_fault(exc) is None:
        raise
    return _failure(request, "UNAVAILABLE", storage_text(storage_fault(exc)))
```

`storage_text("full")` is `STORAGE_FULL_TEXT`; anything else is `STORAGE_TEXT`. `UNAVAILABLE` is already 503 and retryable in `guard.error_mapping`.

- `STORAGE_FULL_TEXT`: "The drive that holds the knowledge base is full or over its quota. Free space, then retry the same request."
- `STORAGE_TEXT`: "Reading or writing storage failed. Check the drive that holds the knowledge base, then retry the same request." It claims no write and no full disk, so it is also true for a failed read.
- `UNFINISHED_TEXT`: "Processing did not finish. Retry the same request; if it repeats, check free space on the drive that holds the knowledge base."

**Receipts.** The dispatcher keeps the classified fault of the receipt it could not write, after its own cleanup:

```python
# _run_batches, both `except OSError` clauses (batch, completion marker)
except OSError as exc:
    if storage_fault(exc) is not None:
        raise
    continue            # completion marker: return False

# dispatch_next
failure = None
try:
    retry = not self._run_batches(...)
except (OSError, sqlite3.OperationalError) as exc:
    if storage_fault(exc) is not None:
        failure = exc
    elif isinstance(exc, OSError):
        raise
    retry = True
finally:
    self._finish_attempt(job, lease, retry)
if failure is not None:
    raise failure
```

`_finish_attempt` runs exactly as for any other unfinished attempt, so the lease, the queue and the retry count are handled as today. The fault leaves `prepare_capture` (its `finally` still discards finished preparations), passes `qualified_capture_store` and gets the full or I/O text from the facade clauses. An incomplete receipt without a classified fault is still `BlockingIOError`, so `UNFINISHED_TEXT`. A fault that an evidence worker raises is caught by the worker clause before persistence and is never classified.

**Bindings.** `_record(path, value)` publishes a record atomically, under the locks its callers already hold (`from os import fsync, replace`):

1. open the sibling `path.name + ".new"` with `publish._file(create=True)`, `_qualify` it, `truncate(0)` (a left-over of a crash is overwritten), write the 32 bytes, flush, `fsync`, close;
2. `replace(staged, path)`, then `_sync_directory(path.parent)`;
3. if step 1 or 2 fails, unlink the staged file (an `OSError` there is ignored) and re-raise.

The adopting branch of `_claim`, which staged by itself, becomes a plain `_record(reverse, namespace)`. The registry scan reads only `*.binding`, so a staged file is never taken for a claim. Existing bindings are verified as today. Limit: a torn record left by an older version stays refused.

Startup (S4). `storage_error` also takes `sqlite3.OperationalError`; when `storage_fault` is not `None` it returns `LabError` `STORAGE_UNAVAILABLE`, `retryable=True`, the S1 text, action "Free space on the drive, then start again." or "Check the drive, then start again.". `build_service` calls it from two places:

1. The first `try` (`prepare_data_root` for the data root and for `lab/`) already passes every `OSError` to `storage_error`, so a full disk in the `mkdir` of `_provision` gets the new answer with no edit there.
2. The second `try` (the `lab2:` claim and the service build) re-raises `NamespaceBusy` and maps `NotFound`; both stay. Add, after them:

```python
except (OSError, sqlite3.OperationalError) as exc:
    if storage_fault(exc) is None:
        raise
    raise storage_error(exc) from None
```

Intended changes of behaviour: a `TimeoutError` raised inside the capture store is now `TIMEOUT`; another `OSError` that reaches the facade is `UNAVAILABLE` (today `NOT_FOUND` from the two wrappers, else `PERMANENT_FAILURE` on the CLI or an MCP internal error); `kb reindex` records `UNAVAILABLE` for such a source; `kb remove` answers a storage fault of a file or marker with its own "Remove could not finish. Run it again." (today "Source not found.").

`installcheck.py` catches `OSError`, so its answer is unchanged; `read_pinned` (no caller in `src`) now raises on a storage fault. Limits: a fault that `_qualify` itself turns into `NotFound` (reading the permissions of a path) stays `NOT_FOUND`; SQLite errors inside `_preflight_legacy` keep today's answer; a SQLite disk-full error in `kb remove` or `kb embed` still ends in the CLI catch-all (follow-up).

## 2. A named snapshot (P1–P7)

In `Facade._execute`, replacing the lines that set `snapshot` and `current`:

```python
_PINNABLE = frozenset({"search", "trace", "read", "context"})
snapshot = identity.snapshot
requested = request.get("snapshot")
if snapshot == "latest" and operation in _PINNABLE and isinstance(requested, str):
    snapshot = requested
...
current = replace(identity, policy_epoch=epoch, snapshot=snapshot)
```

The rest is today's code. `guard.forward` checks today's actor, namespace and scopes before any pin. `resolve_pin` in `LocalEvidence.execute` admits only the current generation, so an older id is `SNAPSHOT_EXPIRED` (`CURSOR_EXPIRED` when continuing a page). A malformed value fails request validation as before. A pinned identity still refuses every other value.

- Replaced or removed source (P5). Every publish is a new generation, also the one wave 1237's `unpublish` makes. The old id is then not current, so it expires; the old `ref` is not in the new generation (a new revision replaces the old one), so it is `NOT_FOUND`.
- Removed scope (P6). The guard refuses the removed scope on each request. A still-granted set may name the id, but `lookup_pinned` returns only refs visible to that set, so the old `ref` is `NOT_FOUND`.
- Search by meaning. A named snapshot can only be the current generation, so the vectors used are those of today's `latest` search.
- Empty index. `evidence-empty` is a valid id while nothing is published.
- Bound: the local evidence service returns `next_cursor: null` for search and trace, so continuing a page over a named snapshot occurs only with a paging dispatcher.

`capabilities` (P7) keeps `latest` only, and says so, but only to a caller the guard admits:

```python
named = (operation == "capabilities" and identity.snapshot == "latest" and isinstance(requested, str)
         and requested != "latest" and request_fields.describe(operation, admission) is None)
if named:                                  # the original envelope is valid
    admission = admission | {"snapshot": "latest"}
...                                        # guard.forward and the policy-epoch check, as today
if named:                                  # before the pin lookup and the dispatch
    raise _Rejection("INVALID_REQUEST", 'Invalid request. Check: snapshot (capabilities takes "latest" only).')
```

An invalid envelope is not changed, so `guard.forward` rejects it with its field paths. A foreign scope, an unknown scope and a foreign namespace are refused by the guard on the admission copy with the one `DENIED` text, so the named value tells nothing about them.

Its result has no snapshot, so no agent gets an id from it. `status` and writes keep today's `DENIED` for a named snapshot.

## 3. Texts an agent can act on (A2, A4, A5, A6)

`_failure` takes its default text from a small table, then from the code name as today. `_Rejection` may carry a text: `except _Rejection as exc: return _failure(request, *exc.args)`.

| Code | Text |
|---|---|
| `DENIED` (all paths) | "Access denied: this action, namespace, scope_ids, snapshot or ref is not granted here. Use only values this server grants." |
| `SNAPSHOT_EXPIRED`, `identity.snapshot` is `latest` | "This snapshot is no longer current. Send snapshot \"latest\" and search again." |
| `SNAPSHOT_EXPIRED`, pinned identity | "This server is pinned to a snapshot that is no longer current. The operator must update the server's pin." |
| `TIMEOUT` | "The request ran out of time. Server time is T; send a deadline_at later than that and at most N ms after it." |
| `BUDGET_EXHAUSTED`, at admission, capped operation | "Over a service limit. Server time is T; send a deadline_at later than that and at most N ms after it. budget.max_fanout is at most M." |
| `BUDGET_EXHAUSTED`, at admission, other operation | "Over a limit: content_utf8 is larger than budget.max_bytes or the capture size limit." |
| `BUDGET_EXHAUSTED`, from a handler | "Over a limit: check budget.max_bytes, budget.max_tokens and budget.max_fanout." |
| `INVALID_REQUEST`, from request validation | "Invalid request. Check: budget, payload.mode." |
| `INVALID_REQUEST`, other | "Invalid request." as today |
| `NOT_FOUND`, `Refused` | unchanged |

T is the facade's clock, `isoformat(timespec="milliseconds")` with `Z`. N and M come from `self._slo`; a sentence about a cap appears only when that cap is set. In `TIMEOUT` the "at most N ms" part appears only when the cap is set and the operation is in `guard.CAPPED_OPERATIONS`.

Why this closes the clock case (A6): `guard.forward` rejects a deadline beyond the cap before it tests expiry. So a clock that is ahead gets `BUDGET_EXHAUSTED`, one that is behind gets `TIMEOUT`, and both texts give the time and the window to use. Both come before authorization and tell only the server time and configured limits. `guard.py` is not edited:

```python
except cks.ContractViolation:            # a ValueError subclass, so it comes first
    raise _Rejection("INVALID_REQUEST", request_fields.describe(operation, admission)) from None
except ValueError as exc:
    if str(exc) != "BUDGET_EXHAUSTED":
        raise
    raise _Rejection("BUDGET_EXHAUSTED", self._limit_text(operation, now)) from None
```

In `execute`, the `TimeoutError` clause passes `self._timeout_text(operation)` when the code is `TIMEOUT`. That clause (lease code) and the `_Rejection` clause pass the pinned text for `SNAPSHOT_EXPIRED` when `identity.snapshot` is not `latest`, since the guard answers such a server `DENIED` to `latest`.

Scope: these are the texts of `Facade.execute`. Refusals of the MCP transport and of CLI handlers outside the facade stay.

Field paths, new `application/request_fields.py`, `describe(operation, request) -> str | None` (`None` when the request is valid):

- run the request validator `cks.py` already builds (`cks.default()._validator(cks.default()._stem(operation, "request"))`);
- path = `error.absolute_path` joined with "."; for `required` append each missing name; for `additionalProperties` give the parent path and "(unknown field)";
- a string part is shown only if some contract schema declares it as a property name, else `*`; array indexes are shown; an empty path is "request";
- sorted, unique, at most 5. Never a value, never `error.message`.

It uses two private methods of `cks`; `contracts/` is not edited.

## 4. The tool list and the first call, 5. Empty index

Merged with SURFACE (A1, A3, L2, L3, the server-filled deadline). This lane adds only the search modes (A7); its MCP tests use the rest.

Today `_search` answers `hybrid` when the configuration has `semantic`, but `_input_schema` narrows `mode` to `SERVED["search"]["mode"]` = `exact`, `lexical`. An agent that follows the tool list never finds the search by meaning.

```python
# application/evidence.py, LocalEvidence, beside deadline_ms and fanout_cap
@property
def search_modes(self) -> tuple[str, ...]:
    """The search modes this service answers; hybrid needs a semantic configuration."""
    modes = tuple(mode for mode in SERVED["search"]["mode"] if mode != "hybrid")
    return (*modes, "hybrid") if getattr(self._config, "semantic", None) is not None else modes
```

- `_search` tests `payload["mode"] in self.search_modes` instead of its own condition: what is offered and what is answered have one source. The filter keeps the rule of `test_hybrid_unconfigured_is_unsupported_and_never_opens_model`: listing `hybrid` in `SERVED` does not configure it.
- `mcp/stdio.py::_input_schema` takes `search_modes: tuple[str, ...] | None = None`; for `search` with `served=True` a value that is not `None` replaces the `mode` enum. `serve` passes `getattr(facade, "search_modes", None)`, as it does for `deadline_ms`; a facade without it keeps today's list.
- `_grant` adds one clause, `("payload", 'payload.mode "hybrid" also finds passages by meaning')`, only when the tool is `kb_search` and the modes hold `hybrid`.
- Building the list opens no model. With `tools=None` nothing changes.

## 6. Redaction is announced (L5)

`application/redact.py` gets `count_redactions(value) -> int`. It walks the raw result exactly as `redact_json` does (strings, list items, dict keys and values, so also metadata and warnings), applies the same patterns in the same order and counts only replacements that change the text; an already redacted value counts 0.

In `Facade._execute`, after `safe = redact_json(...)` and before `guard.validate_result`, a count N above 0 puts one entry first in `safe["warnings"]`:
`{"code": "REDACTED", "ref": None, "safe_message": "Secret-like values replaced with [REDACTED]: N."}`.

If the list already holds 100 entries, room is made first, by a rule that knows no code by name:

1. Among entries with a `ref`, take the code with the most entries (first in the list on a tie). If it has at least two, replace them, at the place of the first, by one entry: same code, `ref: None`, `safe_message` "N sources: " + the shared text when all have the same one, else "N sources have this warning." (cut to 512).
2. Otherwise remove the last entry whose code occurs more than once. The contract has 16 codes, so there is one.

So every code that was present is still present: missing files, unavailable partitions and unavailable channels stay announced. `REDACTED` is already in the contract. Cost: one more pass, linear in the serialized result with metadata and warnings.

## Worked agent session (invented data, not run)

Sources: `notes/harbour.md` "Harbour note: the spare lantern wick is in locker seven." and `notes/회의록.md` "회의록: 등대 랜턴 점검은 매주 금요일에 한다." The service grants namespace `local`, scope `local`, with a 5000 ms cap.

1. `tools/list`: each description carries the grant text above; `deadline_at` is not required.
2. `kb_search` with namespace `default` → `DENIED`, the §3 text.
3. Corrected, `budget` left out → `INVALID_REQUEST` "Invalid request. Check: budget."
4. `kb_search` "lantern", no `deadline_at` → `OK`, one hit, `snapshot` "G1".
5. `kb_read` of the hit with `snapshot` "G1" → `OK`.
6. A file is added. `kb_read` with "G1" → `SNAPSHOT_EXPIRED`, "… Send snapshot \"latest\" and search again."
7. `kb_search` "랜턴" with `latest` → `OK`, `snapshot` "G2".

## Rejected options

- Raising the `capabilities` field error before the guard: it would answer a request that is not granted.
- Relaxing the guard's deadline cap or snapshot check: authorization and limits stay as they are.
- A literal example date, or a date generated at session start: both go stale.
- Serving retained older generations: not asked, and it would keep removed sources readable.
- A side channel (a recorded last fault) from the dispatcher instead of the exception: a second state to keep in step.
- Repairing a torn binding on read: it would accept a record nobody verified.
- Cutting the warning list to 100: it drops notices silently.
- New codes `STORAGE_FULL` or `EMPTY_INDEX`: a contract change for what a text can say.
- Echoing the bad value, or naming the refused scope: leaks.
