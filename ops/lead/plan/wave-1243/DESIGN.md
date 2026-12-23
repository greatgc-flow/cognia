# Wave 1243 design

Base is cognia `dev` at `b6ab506`. ANSWERS starts on this base. STORAGE takes the ANSWERS merge and its own gate. Paths start at `src/cognia/` unless given in full.

## 1. Named snapshots (P1–P7)

In `Facade._execute`, use the string request selector for search, trace, read and context under a `latest` identity. Otherwise use the identity's selector. Give the admission identity that selector and the current policy epoch. Run the existing guard, cursor checks and identity-epoch check before resolving the pin. For a continuation, keep the existing cursor-stripped admission request and check the cursor against the chosen manifest. Keep the actor, manifest, query and policy epoch bindings. The local resolver accepts `latest` and the current generation. Forward the resolved manifest in both envelope and identity. If the initial lookup cannot resolve the selected pin, return `SNAPSHOT_EXPIRED` on a first call and `CURSOR_EXPIRED` on a continuation. After retrieval and raw authorization, a failed final search or trace pin recheck still gives `CURSOR_EXPIRED` on either page. Keep the final epoch check and `test_d8_stable_final_pin` for both operations. Pinned identities, status and writes keep their selector rules.

For `capabilities` under a `latest` identity, use `request_fields.describe` to check the original envelope when its selector is a string other than `latest`. If valid, substitute `latest` in the admission copy, run the normal guard and epoch checks, then reject before pin or dispatch with `INVALID_REQUEST` and `Invalid request. Check: snapshot (capabilities takes "latest" only).` If malformed, run ordinary admission on the original and reuse the preflight text on validation failure. A valid ungranted envelope gets the fixed denial. Keep `latest` and pinned-identity behavior.

The current evidence pointer advances when another source publishes, a revision replaces an old one, or a source is removed. Old IDs expire. Read and search under `latest` no longer see removed revisions. Trace retains its existing tombstone lookup under the current generation. As on `dev`, changed grants take effect for a newly started service. P6 proves this at the same current generation. A read in a retained scope succeeds, a revoked scope fails admission, and its ref cannot be found using the retained scope. `evidence-empty` remains the current ID before first publication.

### ANSWERS follow-up

**A running MCP session keeps the grants of its start; reload or deny on change.** Decide before connecting a real knowledge base. ANSWERS keeps the startup-bound grants and epoch.

## 2. Facade errors (A2, A4–A6)

| Case | Exact safe message or construction |
|---|---|
| `DENIED` | Access denied. Use only the actions, namespace, scope_ids, snapshots and refs granted by this server. |
| `SNAPSHOT_EXPIRED` for a `latest` identity | This snapshot is unavailable. Send snapshot "latest" and search again. |
| `SNAPSHOT_EXPIRED` for a pinned identity | The server's pinned snapshot is unavailable. Ask the operator to restore or update the pin. |
| `TIMEOUT` | The request ran out of time. Server time is T. Send a deadline_at later than that and at most N ms after it. |
| `BUDGET_EXHAUSTED` at admission for capped operations | Over a service limit. Server time is T. Send a deadline_at later than that and at most N ms after it. Set budget.max_fanout to at most M. |
| `BUDGET_EXHAUSTED` at content admission, D ≤ C | content_utf8 uses D UTF-8 bytes. If this service accepts content capture, shorten it to at most B bytes or set budget.max_bytes to at least D. Otherwise use the capture route this service offers, or ask the operator to enable content capture. |
| `BUDGET_EXHAUSTED` at content admission, D > C | content_utf8 uses D UTF-8 bytes and exceeds the C-byte capture limit. If this service accepts content capture, use at most B bytes in each request. Otherwise use the capture route this service offers, or ask the operator to enable content capture. |
| `BUDGET_EXHAUSTED` from read | The read exceeded a budget limit. If the passage exceeds budget.max_bytes, increase it within the allowed range and retry. |
| `BUDGET_EXHAUSTED` from context | The context does not fit. Increase the limiting value among payload.max_tokens, budget.max_tokens and budget.max_bytes within its allowed range, or narrow the query. If the service supports partial context, set payload.strict to false. |
| `BUDGET_EXHAUSTED` from other handlers | Over a limit. Check budget.max_bytes, budget.max_tokens and budget.max_fanout. |
| `INVALID_REQUEST` from request validation | Invalid request. Check: PATHS. |
| Other invalid requests | Invalid request. |

T is the sampled UTC admission clock, truncated to milliseconds and formatted with Z. Sample again for a later raised or returned timeout. N and M come from the facade SLO. Use the deadline upper bound only for a capped operation with that cap set. Otherwise end the sentence after `later than that.` Omit the fan-out sentence when unset. `guard.CAPPED_OPERATIONS` is read, search, trace and context. D is the UTF-8 byte count, C is `guard._CAPTURE_BYTES` (1048576) and B is the lesser of C and `budget.max_bytes`. LocalEvidence captures registered paths. Shipped MCP offers read tools. Local context takes the minimum of the three request limits and has a fixed group cap.

At admission, catch `ContractViolation` before `ValueError` and raise `_Rejection("INVALID_REQUEST", text)`. Describe the admission envelope, falling back to generic text if it is valid. Translate admission `ValueError("BUDGET_EXHAUSTED")` using the matching guard check. Use the sampled time for admission expiry. Use `The service lease expired. Ask the operator for a fresh lease.` for lease expiry. For `TIMEOUT` with `lease.deadline_utc <= now`, append `Ask the operator for a fresh lease.` Give `_Rejection` a `code` and optional `text`, and keep `super().__init__(code)`. Share the §2 mapping for raised and returned errors. For a validated handler result, replace mapped text on the public copy before redaction and keep the raw result for authorization. Use the original identity for pin expiry. Keep `Refused` text, other code mappings and HTTP and retry metadata handling. Set the canonical denial in `_failure` for every denial branch.

Bound the redacted public error message before validation as specified in §5.

### Field paths

Add `application/request_fields.py::describe(operation, request) -> str | None`. Use `cks.default()._validator(cks.default()._stem(operation, "request"))` and `iter_errors`. Resolve each `$ref` with the validator's registry and URI scope while walking the error path. Return None for a valid envelope and the complete §2 validation message otherwise.

1. Use `ValidationError.absolute_schema_path` to locate the schema branch and `absolute_path` for array indexes. Show only properties declared at that location. Replace dynamic object keys with `*`, even when the key matches a declaration elsewhere. Render array indexes as `[n]` and an empty path as `request`.
2. For `required`, compare `validator_value` with the instance object's keys and append each absent declared field. For `additionalProperties`, use only the containing path followed by ` (unknown field)`.
3. For `oneOf` or `anyOf`, first select a unique branch when a present declared property matches its branch `const` and excludes every sibling. Otherwise select a branch if exactly one has a present field declared in its `properties` or `required` and unique among siblings. Recurse into that branch's context errors by their first relative schema-path index. Use the enclosing field when the choice or context is empty.
4. Sort and deduplicate paths and use the first five joined with comma and space. Use the generic invalid message if there is no path. Never read `error.message` or interpolate instance values, unknown key names or exception reprs.

## 3. Tool list (P1, A7)

Add `LocalEvidence.search_modes`. Filter hybrid out of `SERVED["search"]["mode"]` and append it once when `getattr(self._config, "semantic", None)` is set. Use the property in `_search` and keep the served view check. For allow-listed search, `serve` passes `getattr(facade, "search_modes", None)` to the new optional `_input_schema` keyword `search_modes`. With no supplied tuple, use the served modes with hybrid removed. When the offered search enum contains hybrid, add the `_grant` clause `payload.mode "hybrid" also finds passages by meaning` under the `payload` field. Listing reads configuration and opens no model.

In `_grant`, for an allow-listed search, read, trace or context with a `latest` identity, use the snapshot clause `snapshot "latest" or the snapshot returned by search while it is current`. Keep the current pinned, capabilities and other tool clauses and the descriptions and schemas for `tools=None`.

## 4. Empty index

SURFACE already distinguishes an empty index from no hits and fills missing read-tool deadlines. A7 uses that behavior.

## 5. Redaction notice (L5)

Share the traversal and ordered regex substitutions between `redact_json` and a counted variant in `application/redact.py`. Return JSON and the number of replacements that differ from the match, including dictionary keys and nested values. Existing `redact_json` callers still get only JSON. In `Facade._execute`, count on the result copy with the safe request ID. When N is positive, remove prior `REDACTED` entries, shorten each remaining message over 512 characters to `…` and its last 511 characters, and make room for one entry. Prepend `REDACTED` with `ref: null` and `safe_message: "Secret-like values replaced with [REDACTED]: N."` With zero changes preserve the list and order. Keep public schema validation followed by authorization of the raw result.

After redaction and before public validation, bound any remaining public `error.safe_message` to 2,048 characters using `…` plus its last 2,047 characters if it exceeds the bound. Keep the redaction count from before shortening and authorize the unchanged raw result.

Add `application/warnings.py::make_room(warnings, limit)` for the producer and facade. Each passes limit 99 and at most 100 entries. Above that limit, apply the first matching rule once. Group by code and message in list order, then make at most one pair scan, remembering the first same-code pair for rule 3. Put the summary at the earliest replaced position and leave other entries in order. The facade supplies redacted, bounded messages.

1. Replace the first group of two or more entries with equal code and message by one entry with that code and `ref: null`. For a shared message use `"N notices. " + message` if it fits 512 characters, otherwise use the full shared message. If all omit the message, omit it in the summary.
2. With no equal-message group, take the first same-code pair whose present messages fit when joined with one space. Keep both complete messages in original order, with the same code and `ref: null`. A missing message contributes no text.
3. If every same-code pair exceeds the bound, summarize the first pair in the same way using the last 254 characters of each, with `…` before each truncated excerpt. This keeps the action at the end of current long per-file notices. Arbitrary third-party text can lose detail under the schema bound. Every existing code survives. The lexical fallback and `kb embed` notices fit together in full. They share a code and can be tested together in a synthetic result. In the current hybrid producer the model failure and skipped-vector branches are mutually exclusive, but legacy Korean-index notices can accompany either.

In `_warn_missing_files`, keep individual warnings where they fit. If confirmed missing-file notices would exceed 100, make room for one entry and append today's count summary last. A full product list here has repeated partition, legacy or skipped notices, so rule 1 preserves its distinct instructions in full. All missing-file messages end with the same `kb remove` action, which rule 3 preserves for long paths.

In `LocalEvidence._pack`, pass `warning_limit=98` to `_search_hits` for its two trailing notices. Add this keyword with default 100 to `_search_hits` and pass it as the limit to `_lookup_report`. Keep raw results valid before the facade can count redactions. The canonical `DENIED` and `NOT_FOUND` envelopes still carry an empty warning list.

## Worked session

The tool list grants namespace `notes` and scope `local`, gives the snapshot clause from §3, and lists the 5000 ms search deadline cap. A published source contains “The spare lantern wick is in locker seven.”

1. Search for `lantern` with namespace `default` and receive the §2 denial. Use `notes` and omit `budget` to receive `Invalid request. Check: budget.`
2. Add a valid budget and leave the deadline out. Search returns a hit at G1. Use G1 as the snapshot for the next search, read, trace or context call while it is current. Read the hit with G1 and get its text.
3. Publish a second file containing “등대 랜턴 점검은 매주 금요일에 한다.” The read at G1 asks the agent to search again with `latest`. Search for `랜턴` to receive the new generation.

## 6. STORAGE — L2

### S-A. Classify required I/O once

Add standard-library-only `storage/faults.py::storage_fault(exc)` returning `"full"`, `"io"` or `None`.

| Kind | Native causes |
|---|---|
| Full | `ENOSPC`, `EDQUOT` when present, Win32 39 and 112, SQLite `SQLITE_FULL` (13). |
| I/O | `EIO`, Win32 21 (`ERROR_NOT_READY`), 23 (`ERROR_CRC`), 29 (`ERROR_WRITE_FAULT`), 30 (`ERROR_READ_FAULT`) and 1117 (`ERROR_IO_DEVICE`), SQLite `SQLITE_IOERR` (10). |

Use `OSError.winerror` and `errno`. For SQLite `OperationalError`, compare the low byte of `sqlite_errorcode` so extended codes count. For a missing or null SQLite code only, match exactly `database or disk is full` or `disk I/O error`. Other errors stay unclassified.

At any required I/O catch between the primitive and its surface, let the classified exception through before mapping to absent, empty, refused, damaged, incomplete or degraded. Native ACL and handle adapters must first produce the real OS error. Use the ACL function's returned status for `GetNamedSecurityInfoW` and read last error immediately on a failed `GetAce` or failed handle-path sizing or fill call. Keep descriptor cleanup, ACL shape and link checks. No native text or path goes in the retry response.

Use explicit stat, open and type checks for required probes. Python 3.14's pathlib predicates can hide device errors. The strict capture config path includes the diagnostic reread and the final lookup during unconfigured rendering. Only confirmed missing or non-directory can stand for absence. Use the single existing managed lstat for managed paths, preserving its refusal checks. Required directory creation may accept an existing directory only after `FileExistsError` and an explicit type check. Required resolution starts strict so a classified device error escapes before fallback. Allow missing suffixes by resolving the existing prefix strictly. For a missing optional config file, confirm absence by opening it and keep the original lexical and resolved location checks. A dangling config link stays unusable. Keep existing permission and invalid-path handling. Advance a disk-free lookup to a parent only for expected absence. For lab startup pass the already qualified absolute root to both engine constructors with keyword-only `qualified_root=True`. Both skip resolving that root in this mode, including when llama.cpp uses it as the missing-runtime executable placeholder. Existing constructor defaults and optional runtime discovery stay in use.

### S-B. Put fallbacks inside optional work

Required publication pin and hold, capture-store visibility and lexical verification (including dense candidate anchors) must reach the same boundary as a lexical read. In `Publisher.search_semantic`, scope the sidecar fallback to validation and iteration of the vector sidecar. Add a keyword-only `vector_fallback=False` and use `True` only from hybrid search. With the opt-in, a sidecar OS or SQLite exception returns `None` for lexical fallback. All pin, visibility, artifact and lexical work is outside that catch. In `_search_hybrid` treat `None` as the existing vector failure, and re-raise classified exceptions before its existing unclassified fallback. Direct callers keep the existing behavior. A required index read escapes before the hash-based damage check. A classified failure in a required hash check also escapes.

Keep catalogue and verified-stamp refresh best effort. The catalogue repairs only known native corruption codes. An error without a code takes the optional failure path. Keep model discovery and fallback, optional runtime discovery and staging cleanup, auto-embed, and doctor/installcheck reports. For the optional import-file notice, ignore an OS error probing the import file unless it confirms absence. Its capture-store visibility and origin reads are required. In explicit embed, command-wide required reads propagate and the per-source loop still records `SEMANTIC_STORAGE`. In reindex, the two enumerations are command-wide and the capture loop keeps a report per source.

### S-C. Keep durable state retryable

- Add `IncompleteReceipt(BlockingIOError)` at the real missing-marker or missing-batch exit from `read_completed`, with its current message. Add a dispatcher completeness check taking the task, registration major, inputs and execution identity. Reuse `_task_registration`, `_receipt` and the receipt's matching marker and all-batch check. Use it for both the dispatch gate and the retained-preparation sweep in `prepare_capture`, with each preparation's own inputs and identity. Keep enqueue's fingerprint refusal and join's `INVALID_JOIN`. A matching marker with a missing batch remains incomplete. The next attempt reuses extant batches, fills the gap, writes the marker and joins. Leave the marker-only check for cancel's existing decision.
- In dispatch, let a classified attempt fault escape after retry bookkeeping. Keep the queued retry under the existing lock and release the active slot and admission even if retry bookkeeping fails. If the retry write alone fails with a classified fault, surface it and leave the job pending for ordinary lease recovery. An already recorded classified attempt takes precedence over retry and sweep failures. Keep one dispatch attempt per request, ordinary persistence retry and worker/IPC failure behavior.
- Keep the first observed classified fault through stream close, stage removal and SQLite rollback. Close a successful stream before replacement. Keep existing transactions and lock order, let a lone close or commit fault propagate, and close failed startup connections. Preserve a classified body error at the connection-context boundary and a classified commit error when it is available as the chained cause. Keep the normal transaction context and its rollback order. Keep current unclassified cleanup behavior.
- Write new forward, reverse, adoption and import-intent bindings through `namespace._record` with a sibling `.new` stage under the current locks. Qualify any existing stage and the opened stage before truncate. Write all 32 bytes, verify the length, flush, sync, close, replace and sync the parent. A short write raises the classified OS I/O error from S-A before replace. Remove only a verified failed stage. A successfully replaced record stays installed. Use `_record(reverse, namespace)` directly for adoption. Existing formats, binding verification and the registry's `.binding` scan stay in use.

### S-D. Translate at the surface

Place the three texts and `classified_storage_text(exc) -> str | None` alongside the existing `BUSY_TEXT` in `application/facade.py`.

| Text | Exact message |
|---|---|
| `STORAGE_FULL_TEXT` | A drive used by the knowledge base is full or over its quota. Free space, then retry the same request. |
| `STORAGE_TEXT` | Reading or writing storage failed. Check the knowledge base and import drives, then retry the same request. |
| `UNFINISHED_TEXT` | Processing did not finish. Retry the same request. If it repeats, check free space on the drive that holds the knowledge base. |

- **Facade.** Map classified faults and the typed unfinished receipt during pin lookup, dispatch or final pin to retryable `UNAVAILABLE` (503). Keep `Refused`, busy, not-found, permission, conflict and timeout mappings for their existing causes. In `qualified_capture_store`, mark entry before store construction, pass classified faults and typed incomplete receipts through, and wrap other post-entry OS faults as `QualifiedCaptureIOError` in `storage/faults.py`, retaining the original cause. Keep confirmed missing, permission and timeout handling as today. A generic probe before entry still gives `NOT_FOUND`. The facade maps the qualified capture I/O error to `STORAGE_TEXT`. Unclassified SQLite errors retain their current escape path.
- **CLI.** For capture opt into `preserve_storage_faults=True` at both `open_evidence` seams. Thread it through `load_local_config`, `evidence_config.load/provision/diagnose` and `wiring.load_evidence_config` and their path helpers, including the final root comparison. Default callers keep their existing signatures at the seams and their current behavior. Wrap both capture's pre-facade open and the unconfigured response's config-location lookup. For remove check the classifier before the existing generic OS retry catch. Map classified command-wide reindex, embed and remove faults at the CLI boundary with the same helper. Keep ordinary remove retry, per-source outcomes and existing validation. Leave established doctor and optional reporting paths in use.
- **Startup.** In `build_service`, map classified OS/SQLite faults from config location and read, root preparation, namespace claim and required service build through `storage_error`. `open_namespace` lets classified faults through its startup and legacy-reader catches. Its yielded body uses the caller's boundary. Use `LabError(ErrorInfo(code="STORAGE_UNAVAILABLE", stage="startup", retryable=True, ...))`, the matching message and action `Free space on the drive, then start again.` or `Check the drive, then start again.` Keep startup busy precedence, ordinary private-storage refusals and existing config diagnostics. Unclassified SQLite from claim or build still escapes. Unwind ownership on failure.

### Follow-ups

- Paired storage failures in a write and stream close, or in a commit and rollback, need separate fault runs. If a driver replaces a commit error without chaining it, the outer boundary cannot recover that cause.
- The non-capture CLI and MCP bootstrap still use permissive config discovery. A drive fault there can look unconfigured before the evidence facade exists. Changing the discovery contract across its other callers is outside this lane.
- Low-level `read_pinned` and quarantine have no current evidence command of their own. Shared probe changes apply to them without their own operation cases.

## Rejected options

- Reveal the capabilities snapshot rule before admission. That exposes detail to an ungranted caller.
- Serve past generations. Removed content could return.
- Truncate warnings by position. The final entry can give the only recovery instruction.
- Repair a torn binding on read. Verification cannot establish what was written.
- List failing catches as the coverage check. A new call to the same primitive can reintroduce a silent fault.
