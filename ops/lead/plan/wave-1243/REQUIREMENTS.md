# Wave 1243 requirements

Base is cognia `dev` at `b6ab506`. L1 ANSWERS covers M3, the remaining M4 work, A7 and L5 and has no STORAGE dependency. L2 STORAGE covers M2 and takes the ANSWERS merge as its base. PLAN gives each lane's start and merge gates. A1, A3, L2, L3, the server-filled deadline, and L6 are merged. Wave 1241 owns H1 and M1. U means unit and I means integration.

## ANSWERS — L1

| ID | Acceptance | Level |
|---|---|---|
| P1 | A `latest` identity can use the generation returned by search in search, read, trace and context while it is current. The allow-listed descriptions for all four tools say `snapshot "latest" or the snapshot returned by search while it is current` for this identity. The real session follows the clause for all four tools. | U, I |
| P2 | Publish another source and read with the previous generation. Expect `SNAPSHOT_EXPIRED` and the recovery text. | I |
| P3 | A named snapshot uses the same policy and epoch as `latest`. Revoked actors and ungranted scopes receive `DENIED` before pin lookup or dispatch. A valid search and its continuation use the named generation under a `latest` identity. Changing the selector to another generation gives `CURSOR_INVALID`. Advancing the policy epoch gives `CURSOR_EXPIRED`. Both fail before pin or dispatch. | U |
| P4 | A pinned identity refuses every other snapshot, including `latest`. Status and writes under a `latest` identity still require `latest`. | U |
| P5 | After replacing or unpublishing a source, reading with its former generation returns `SNAPSHOT_EXPIRED`. Reading the old ref under `latest` returns `NOT_FOUND`, and searching under `latest` finds no old text. Preserve the existing trace of a removed source under `latest`. | I |
| P6 | As on `dev`, changed grants take effect for a newly started service. P6 checks that service after one scope is removed. At the same generation, a read of the retained ref in the retained scope succeeds, the removed scope gets `DENIED`, and reading its ref under the retained scope gets `NOT_FOUND`. | I |
| P7 | A valid and authorized `capabilities` request with a named snapshot under a `latest` identity gets the field error in DESIGN §1. A scope granted only to a second principal, a scope granted to neither principal, and a foreign namespace give the first principal byte-equal `DENIED` errors before pin or dispatch. The granted `latest` call succeeds. | U |
| A2 | CKS request validation failures at the facade name up to five schema field paths, including a missing child in a nested alternative selected by a unique discriminator or field. Values and unknown key names stay private. | U, I |
| A4 | All facade `DENIED` errors have one fixed message. Foreign and nonexistent scopes return identical errors. | U, I |
| A5 | Facade `SNAPSHOT_EXPIRED`, `TIMEOUT` and `BUDGET_EXHAUSTED` carry DESIGN §2 text. Time errors give the applicable clock and deadline bound. Budget errors give the applicable limits and recovery, including the context payload limit and UTF-8 byte advice for services that accept content capture. Keep error codes, HTTP and retry metadata and the existing file refusal texts. | U, I |
| A6 | With a configured deadline cap, an agent with a clock ahead or behind can get a hit by using the time and bound from the error. An MCP read call can also leave the deadline out. | I |
| A7 | The allow-listed MCP search schema and description offer `hybrid` exactly when the service is configured for it. Even if `SERVED` includes `hybrid`, an unconfigured service refuses it and a configured service offers it only once. Listing opens no model. A listed mode finds a dense-only result where lexical finds none. Unfiltered listings retain their existing schemas and descriptions. | I |
| L5 | A public result with changed secret substitutions includes one `REDACTED` notice with the count and no secret. Zero changes preserve the warning list and order. Keep the 100-entry and 512-character warning bounds, every warning code and the distinct product recovery instructions in DESIGN §5. This includes a full hybrid list followed by a missing-file notice, context's two trailing notices and handler errors that retain warnings. Bound public error messages to 2,048 characters after redaction and preserve the error code and retry metadata. Canonical denial and not-found results have empty warnings. | U, I |

## STORAGE — L2

| ID | Acceptance | Level |
|---|---|---|
| S1 | Required I/O for capture (including CLI config before dispatch), publication and evidence access returns retryable `UNAVAILABLE` with the matching DESIGN §6 text. This includes required reads inside hybrid search and command-wide reads in reindex and embed. Reindex keeps failures inside its capture loop attached to their sources. | U, I |
| S2 | After clearing a fault, resend the original capture with the same key and a fresh deadline. It returns `ACCEPTED` without duplicate work, including after four failed requests and when a matching completion marker survives a missing batch. Real incomplete processing uses `UNFINISHED_TEXT`. A classified storage fault keeps its cause through receipt and lease bookkeeping. | U, I |
| S3 | Confirmed absence, unsafe paths, permissions, busy claims and invalid configuration keep their current outcomes. A generic OS error during capture qualification still gives `NOT_FOUND`. An ordinary OS error after qualification, including during store construction, uses `STORAGE_TEXT`. An unrelated SQLite error during publish still gives CLI `PERMANENT_FAILURE`. A new binding is installed only when complete and qualified. | U, I |
| S4 | Classified faults on the required startup path give retryable `STORAGE_UNAVAILABLE` with the matching text and startup action. Remediation lets the same service root start. Startup `BUSY`, its action and capture's `BUSY_TEXT` stay in use. | U, I |

## Limits

- Keep contracts, guard and cursor bindings, current-generation resolution, raw-result authorization, path qualification and existing storage formats.
- Keep the unfiltered MCP list, assembled schemas, preprocessing and transport admission. The new texts apply to calls that reach `Facade.execute`.
- STORAGE uses the same rules on Python 3.12, 3.13 and 3.14. Keep catalogue and vector fallbacks, per-source embed reports, capture auto-embed, and diagnostic behavior at the boundaries in DESIGN §6.
