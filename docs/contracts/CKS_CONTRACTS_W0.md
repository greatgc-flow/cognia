# CKS contracts W0 (lane A) - FROZEN_CANDIDATE

Status: **FROZEN_CANDIDATE**. Every item below is pending approval by the lead, who owns the contract. Nothing here is FROZEN yet.

- Normative source: `docs/design/package/CKS_Pre_TDD_Design_Rev5.md` (Rev.5 sha256 `8cb35026f92fbfb0d6e91e4805426222ac1030cf8d4a7ae5ee36bd2f4d1fe75d`).
- Findings resolved here: `docs/design/package/G0_REVIEW.md` DTO-01..08.
- Machine-readable contract in `contracts/cks/v1/` uses JSON Schema 2020-12. `MANIFEST.json` records the SHA-256 of each schema, index and vector file.
- The loader in `src/cognia/contracts/cks.py` pins the release manifest SHA-256 and checks the file inventory and contents. It rejects symlinks, reparse points and paths that resolve outside the contract root.
- Oracle tests are in `tests/contracts/test_cks_schemas.py` and `tests/contracts/test_cks_review.py`.

## 0. Compatibility rules

- **Base definitions.** The 13 Rev.5 §24.2 base definitions (Ref, Anchor, Budget, SearchRequest, AtomIR, Lease, Approval, ChangeSet, ViewReceipt, Manifest, Coverage, SearchHit, SearchResponse):
  - are kept byte-identical in `rev5_base.schema.json` (`$id` `urn:cks:mvp:contracts:1.0`);
  - are referenced, never edited.
- **Original vectors.** The 13 positive and 13 negative Rev.5 §24.3/§24.4 vectors are reproduced exactly in `vectors/rev5_original.json`, with the source file sha256.
- **ID preservation.** Every requirement and test ID is preserved. Vector cases carry an `oracle` (Rev.5 section) and, where relevant, a `dto` tag.
- **Versions.**
  - Requests stay `version: "1.0"`. Rev.5 §7.4.1 says an unknown major version is rejected before dispatch.
  - Results are `version: "1.1"`; see DTO-02.
  - The schema identifiers for `common`, `search.result`, `trace.result`, `correct.request`, `kb_propose.request`, `restore.result`, `relocate.result` and `status.result` carry the `:1.1` suffix for the tightened validation rules. Request and result envelope versions are independent of schema identifiers.
- **Closed objects.** Every object is closed (`additionalProperties: false`). There are only two exceptions, the pre-dispatch generic envelopes in §3: `envelope.request.payload` and `envelope.result.data`. The operation schemas close both.
- **Regex semantics.** Patterns use ECMA-262 semantics: `$` is end of input and `\d`/`\w` are ASCII. The loader enforces this, so `"S1\n"` never matches `^...$`.
- **Timestamps.** `date-time` must be UTC `Z` (Rev.5 §21.1 "canonical UTC").
- **Shape only.** A schema pass is shape validity, never business validity (Rev.5 §24.2, DTO-07).

## 1. DTO resolutions (each FROZEN_CANDIDATE)

| ID | Chosen option | Rationale | Rev.5 | Exact schema change | Negative oracle (vector ids) |
|---|---|---|---|---|---|
| DTO-01 | Add an optional opaque `payload.cursor` (`common#Cursor`, `^[A-Za-z0-9_-]{1,256}$`) to `search` and `trace`. If a cursor is present, `snapshot` must not be `"latest"`. The server binds the cursor to (actor, query digest, manifest, policy epoch). | Pagination needs a pinned manifest. Opaque tokens hide internals. Binding is a server check. | §7.4.1, §22.1 (cursor tied to actor/query/manifest/policy epoch), §24.2 | `search.request`/`trace.request`: `Payload.properties.cursor` plus `allOf[if payload.cursor then snapshot != latest]`. `rev5_base#SearchRequest` is unchanged and its positive vector still validates against `search.request`. | `search.request.dto01_cursor_with_latest_snapshot`, `search.request.dto01_cursor_not_opaque_token`, `trace.request.dto01_cursor_with_latest_snapshot`. Application oracle: `search.request.dto01_cursor_bound_to_other_query` (SCHEMA_ACCEPT_APP_REJECT, expected `CURSOR_INVALID`/`CURSOR_EXPIRED`). |
| DTO-02 | Structured warnings `{code, ref, safe_message?}`. `code` is a closed `WarningCode` enum; `ref` is an opaque id or null. They ship as result version **1.1**. The 1.0 `SearchResponse` with string warnings remains as legacy. | Avoids a silent change to the 1.0 shape. The closed enum and opaque ref prevent leakage. | §7.4.1 example (`{"code":"PARTITION_TIMEOUT","ref":"p2"}`), §24.2 | `common#Warning`, `common#WarningCode`, `common#ResultVersion` (const `1.1`). Every `<op>.result` uses `warnings: Warnings`. | `search.result.dto02_string_warning`, `.dto02_unknown_warning_code`, `.dto02_warning_ref_is_path`, `<op>.result.version_1_0` (x20), `envelope.result.rev5_s7_4_1_example_verbatim_1_0`. Additionally, `rev5_base#SearchResponse` is rejected by `search.result`. |
| DTO-03 | One common `Result<T>` envelope: `{version, request_id, status, snapshot, data, warnings, usage, error}`, all required. Per-status rules for `data`/`error` are in §3. `Error` is `{code, retryable, safe_message, retry_after_ms?, detail_ref?}` with a closed `ErrorCode` table (§4): `retryable` must match the code, and `retry_after_ms` is allowed only when `retryable`. Hidden existence is returned as `NOT_FOUND`, never as a distinct code. Unknown fields are rejected at every level. | Rev.5 lists distinct codes and the HTTP mapping. Exact `data`/`error` exclusivity removes ambiguity. | §7.4.1, §22.1, §24.2 | `common#Error/FailedError/CancelledError/ErrorCode`, `envelope.result`, `<op>.result.allOf` status branches. The code table is in `operations.json#error_codes`. | `search.result.dto03_*` (8 cases), `<op>.result.success_with_error/success_without_data/failed_with_data/unknown_data_field/status_not_allowed_*`, `<op>.request.unknown_*_field`, `envelope.result.dto03_*`. |
| DTO-04 | `RefV1` = base `Ref` plus the kinds `approval`, `receipt`, `backup`, `report`. `id` is opaque (`^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$`, so no `/`, `\` or newline), `revision >= 1`, and `namespace` is lowercase `^[a-z0-9][a-z0-9_-]{0,127}$`. Each payload/result field narrows the allowed kinds. Paths never replace ids. | Closes the missing kinds without editing base `Ref`. Every base `Ref` vector is a valid `RefV1`. | §21.1-21.2, §22.1, §24.2 | `common#RefKind`, `common#RefV1`, `common#Id128`, `common#NamespaceId`. Typed narrowing uses an `allOf` overlay, for example restore `backup_ref` is kind `backup`, purge targets are `raw` or `source_version`, and patch `base_ref` is `wiki`. | `common.refv1.dto04_unknown_kind/path_as_id/trailing_newline_id/revision_zero`, `restore.request.dto04_backup_ref_plain_string/wrong_kind`, `purge.request.dto04_target_not_raw_or_source`, `read.request.dto04_ref_kind_backup_not_readable`, `trace.request.dto04_ref_kind_receipt_not_traceable`, `patch.request.dto04_base_ref_not_wiki`, `approve.result.dto04_approval_ref_wrong_kind`, `capture.result.dto04_source_ref_kind_raw`, `capture.request.namespace_uppercase`. |
| DTO-05 | `idempotency_key` sits in the request envelope. It is **required** for every mutation, including approve and cancel, and **absent** for reads. Identity (`actor_ref`), `policy_epoch` and `base_revision` never come from the client. The service builds the `trusted_context` (§3): its idempotency scope is (actor_ref, namespace, operation) plus `request_digest`, mutations carry a server-read `base_revision`, and `snapshot` is a pinned manifest id. Reusing a key with a different digest returns `CONFLICT`; a same-digest replay returns the original result with the `IDEMPOTENT_REPLAY` warning. Receipts are typed `receipt` refs. | Centralizes the per-mutation rule and removes the table shorthand gap (approve/cancel). Client identities are hints only. | §7.4.1, §21.3, §22.1, §24.2 | `<op>.request.required += idempotency_key` iff mutation; `trusted_context.schema.json`. The mutation flags equal `operation_review.candidate.json`. | `<op>.request.missing_idempotency_key` (x12), `<op>.request.read_with_idempotency_key` (x8), `<op>.request.actor_in_payload/actor_in_envelope` (x20 each), `approve.request.dto05_reviewer_in_payload`, `trusted_context.dto05_*` (4), `envelope.request.dto05_actor_field`. |
| DTO-06 | Discriminators, limits and cross-field rules, listed after the table. | Makes the candidate's free-form shapes typed and bounded. | §21.2, §21.4, §22.1, §23.1-23.2 | `patch.request#PatchChange`, `common#Edge/EdgeType/LineageRelation/SemanticRelation/JobStatus/StageReceipt/TokenCount/ContextGroup/ProposalData`, result status branches. | `patch.request.dto06_*` (3), `trace.request.dto06_generic_lineage_edge_type`, `trace.result.dto06_lineage_pair_not_allowed/semantic_relation_in_lineage_space`, `search.result.dto06_*` (2), `context.result.dto06_*` (2), `status.result.dto06_unknown_job_state`, `cancel.result.dto06_ok_but_still_running`, `patch.result.dto06_pending_review_without_proposal`, `correct.result.dto06_accepted_without_job`. |
| DTO-07 | Schema pass is not business validity. The application must enforce the invariants listed in §6. Each invariant has a vector labeled `SCHEMA_ACCEPT_APP_REJECT`; the test asserts that the schema accepts it. The application oracle is NOT_RUN until lanes A to D implement it. | A schema cannot see ACL, time, hashes or authority state. | §7.4.1, §22.1, §24.2 | None (intentional). | 8 cases: `correct.request.dto07_anchor_end_not_after_start`, `search.result.dto07_coverage_sets_inconsistent`, `read.result.dto07_valid_interval_inverted`, `approve.request.dto07_expiry_in_past`, `context.request.dto07_max_tokens_exceeds_budget`, `compile.request.dto07_duplicate_source_versions`, `trace.result.dto07_self_loop_edge`, `search.request.dto01_cursor_bound_to_other_query`. |
| DTO-08 | MCP surface is exactly 9 tools. `kb_propose` maps only to the staging operations `patch` and `correct`: payload `{operation: "patch" \| "correct", arguments: <that payload>}`, with the result equal to the patch/correct result (`ACCEPTED`/`PENDING_REVIEW`; never `OK`). `kb_evidence` maps to `trace`. No MCP tool reaches approve, revoke, purge, backup, restore, relocate, shell, traversal or network. The exact MCP SDK and version remain a qualification item (NOT_RUN). | Proposal-only agent access. Approval stays a local reviewer action. | §22.1 | `kb_propose.request/result.schema.json`, `operations.json#mcp_tools`. | `kb_propose.request.dto08_{approve,purge,revoke,compile,shell}_not_staging`, `.dto08_patch_with_approve_arguments`, `.dto08_missing_idempotency_key`, `kb_propose.result.dto08_never_ok_commit`. |

DTO-06 resolution details:
- **Patch.** `changes[]` is `oneOf` three variants:
  - `{op:"set_title", value<=512}`
  - `{op:"set_text", value<=65536}`
  - `{op:"reorder_items", item_refs: unique knowledge RefV1[]}`
  The untyped `{field,value}` form is rejected. Generated Markdown is never parsed as a command.
- **Trace edge vocabulary.** Lineage relations follow the §21.2 typed pairs, directed from derived to input:
  - `parsed_from` span→source_version
  - `chunk_of` chunk→span
  - `extracted_from` atom→span
  - `represents` knowledge→atom
  - `derived_from` knowledge→knowledge
  - `renders` wiki→knowledge
  - `indexes` index_unit→span/chunk/atom/knowledge/wiki

  The semantic space is separate: the §23.1 labels except UNRELATED/UNCERTAIN, applied atom/knowledge↔atom/knowledge. Generic `"lineage"` is rejected.
- **Status variants.** Each operation has its own status set (§2). The rules on `data` are:
  - search OK means `coverage.missing=[]`; PARTIAL means at least one missing target.
  - context PARTIAL means missing coverage or `insufficient_budget`.
  - ACCEPTED requires `job_id`.
  - PENDING_REVIEW requires `proposal_ref` and `proposal_digest`.
  - cancel OK means state `CANCELLED`.
  - purge OK means `PURGED`.
  - backup OK means `verified:true`.
  - restore always has `activated:false`.
- **Job and task states.** These follow the §21.4 states plus terminal `FAILED`/`CANCELLED`.
- **Context.** `TokenCount{value, kind measured|estimated, tokenizer_fp}`, and `max_tokens <= 32768`.

## 2. Facade operations (Rev.5 §22.1), request and result schemas

- **DTO-01.** Search OK/PARTIAL and trace OK return a concrete manifest ID in `snapshot` on every page. A non-null `next_cursor` is valid only on these successful results.
- **DTO-02.** `search.result#CoverageV1_1` includes optional opaque `routing`, preserving the Rev.5 §7.4.1 `"bounded"` example. The typed search vectors validate that example and reject string warnings at result version `1.1`.
- **DTO-04 and DTO-08.** The two correction anchor lists use `correct.request#AnchorV1_1`. It requires an opaque `source_version` reference and rejects drive-qualified IDs. MCP `kb_propose` uses the same correction payload.
- **CONTRACT-1237, origin.** `common#OriginV1` is `{root_id, relative_path, line_start, line_end}`: the registered folder, the path inside it and the first and last line (from 1, `line_end >= line_start`, checked by the service). It is optional and information only: no operation resolves or authorizes anything from it. It appears in
  - `anchors[].origin` of search hits (`search.result#SearchHitV1_2`) and read passages (`common#AnchorV1_2`);
  - `evidence[].origin` of a context group (`common#ContextGroup`) and of a stored proposal (`proposal_read.result`), so that a correction keeps the origin it was sent with;
  - `data.origin` of a trace, for the traced span;
  - `correct.request#AnchorV1_1.origin`, so that an anchor copied from a hit is accepted back.
  - It does not appear in `read.result` `data.ir.anchors`: AtomIR stays on the Rev.5 `Anchor`, which refuses the field.

  The frozen Rev.5 `Anchor` and `SearchHit` in `rev5_base` are unchanged.
- **DTO-06.** Restore and relocate OK receipts require `verified: true`. `JobStatus` requires a typed `proposal_ref` when its state is `PENDING_REVIEW`. It supports optional `source_counts` (total, succeeded, failed, pending, cancelled), `coverage_pending` (target IDs), `view_lag` (revision lag by evidence, atom, knowledge and wiki view) and `resource_stats` (wall and CPU milliseconds, peak memory bytes).

All 20 operations share the request envelope (§3) and their own result schema.
- Request schema: `contracts/cks/v1/<op>.request.schema.json`.
- Result schema: `contracts/cks/v1/<op>.result.schema.json`.
- Mut = mutation (requires `idempotency_key`).

Every operation additionally allows FAILED and CANCELLED (§3).

| Operation | Mut | Payload (request) | Result statuses | Result `data` (success) | MCP |
|---|---|---|---|---|---|
| capture | Y | exactly one of `{root_id, relative_path}` (relative, no `..`/`.`/drive/backslash/control/`:*?"<>|`) or `{content_utf8<=1MiB, origin_key}` | ACCEPTED | `{source_ref: source_version, capture_receipt_ref: receipt, job_id}` | kb_ingest |
| compile | Y | `{source_version_refs: source_version[1..100], profile_id}` | ACCEPTED | `{job_id}` | - |
| proposal_read | N | `{proposal_id}` | OK | `{changeset: ChangeSet, state: ProposalState, evidence: Anchor[], approvals: Approval[]}` | - |
| approve | Y | `{proposal_id, digest, decision APPROVE/REJECT, expiry}` (reviewer = trusted actor) | OK (no job) / ACCEPTED (commit job) | `{approval_ref: approval, proposal_digest, decision, job_id}` | - |
| search | N | Rev.5 SearchRequest payload + optional `cursor` | OK / PARTIAL | `{hits: SearchHit[<=100], coverage: Coverage, next_cursor}` | kb_search |
| read | N | `{ref: knowledge/wiki/atom/span/chunk/source_version/report}` | OK | `{ref, text, ir, anchors, epistemic, dispute, valid_from, valid_to, report}` | kb_read |
| trace | N | `{ref, direction, edge_types: EdgeType[], max_depth<=32, max_nodes<=200, cursor?}` | OK | `{root, nodes<=200, edges: Edge[], next_cursor}` | kb_evidence |
| context | N | `{query, max_tokens<=32768, views, strict}` | OK / PARTIAL | `{groups: ContextGroup[], token_count: TokenCount, omitted_refs, coverage, insufficient_budget}` | kb_context |
| patch | Y | `{base_ref: wiki, section_id, changes: PatchChange[1..100], reason}` | ACCEPTED / PENDING_REVIEW | `ProposalData{proposal_ref, proposal_digest, job_id}` | kb_propose |
| correct | Y | `{target_ref: atom/knowledge/wiki, reason, supporting_anchors, refuting_anchors}` | ACCEPTED / PENDING_REVIEW | `ProposalData` | kb_propose |
| revoke | Y | `{target_ref: content kinds or approval, permit_ref, reason}` | OK / ACCEPTED | `{receipt_ref: receipt, policy_epoch, job_id}` | - |
| purge | Y | `{target_ref: raw/source_version, permit_ref, reason}` | OK (PURGED) / ACCEPTED (PURGE_PENDING) | `{receipt_ref, job_id, purge_state}` | - |
| status | N | `{job_id}` | OK | `JobStatus` | kb_job_status |
| cancel | Y | `{job_id}` | OK (state CANCELLED); postcommit cancel returns FAILED `CONFLICT` | `JobStatus` | kb_job_cancel |
| audit | Y | `{mode structural/semantic, full}` | OK (report) / ACCEPTED (job) | `{job_id, report_ref: report, report: AuditReport}` | - |
| backup | Y | `{destination_id}` | OK (verified) / ACCEPTED | `{job_id, backup_ref: backup, receipt_ref, verified}` | - |
| restore | Y | `{destination_id, backup_ref: backup, verify_only}` | OK / ACCEPTED | `{job_id, receipt_ref, destination_id, verified, activated:false}` | - |
| relocate | Y | `{destination_id}` | OK / ACCEPTED | `{job_id, receipt_ref, destination_id, verified}` | - |
| capabilities | N | `{profile_id?}` | OK | `{service_mode, registry: CapabilityEntry[], dependency_status}` | kb_capabilities |
| doctor | N | `{profile_id?}` | OK | capabilities + `checks: DoctorCheck[]` (the 9 §23.3 checks, PASS/FAIL/NOT_RUN) | - |

MCP-only schema: `kb_propose.request`/`kb_propose.result` (DTO-08).
- Mapping table: `operations.json#mcp_tools`.
- Listing defaults remain an application concern (§22.1: default 20, max 100). Schemas cap hits at 100 and trace nodes at 200 (§22.3).

## 3. Envelope, status semantics, trusted context

**Request envelope** (all operations):
- Fields: `{version "1.0", request_id, trace_id, namespace, scope_ids[1..128], snapshot ("latest" or manifest id), deadline_at (UTC Z), budget: rev5 Budget, payload, idempotency_key (mutations only)}`.
- `scope_ids` is a requested scope; the service intersects it into `effective_scope_ids`.
- The maximum payload of 1 MiB is enforced before parsing (application, §22.1).

**Result envelope** (`version "1.1"`):
- Fields: `{version, request_id, status, snapshot|null, data, warnings: Warning[<=100], usage {wall_ms, tokens_measured|null}, error|null}`.
- Operation validation uses only operation or MCP tool names from `operations.json`. Generic envelopes are available through schema-name validation for pre-dispatch checks.
- Validation errors contain schema paths and fixed messages.

| Status | HTTP | `data` | `error` |
|---|---|---|---|
| OK | 200 | required (operation shape) | null |
| PARTIAL | 200 | required; names the missing coverage / insufficiency | null |
| ACCEPTED | 202 | required; `job_id` required | null |
| PENDING_REVIEW | 202 | required; `proposal_ref` + `proposal_digest` | null |
| FAILED | per error code (§4) | null | required, code != CANCELLED |
| CANCELLED | 409 (provisional) | null | required, code = CANCELLED |

**Trusted context** (`trusted_context.schema.json`, Rev.5 `Ctx`): created by the service and never accepted from clients.
- Fields: `{operation, actor_ref, namespace, effective_scope_ids, policy_epoch, request_id, trace_id, deadline_at, budget, snapshot (pinned, never "latest"), base_revision, idempotency {key, request_digest}}`.
- Mutations require non-null `idempotency` and `base_revision`; reads require both null.
- The idempotency scope is (actor_ref, namespace, operation).

## 4. Error codes (DTO-03; `operations.json#error_codes`)

| Code | HTTP | Retryable | Use |
|---|---|---|---|
| INVALID_REQUEST | 400 | no | schema/limit/size violation, rejected before dispatch |
| UNSUPPORTED_VERSION | 400 | no | unknown major version |
| DENIED | 403 | no | denied when existence may be known |
| NOT_FOUND | 404 | no | absent, **or** existence hidden (indistinguishable) |
| CONFLICT | 409 | no | idempotency digest mismatch; state conflict (postcommit cancel) |
| APPROVAL_MISMATCH | 409 | no | approval digest differs from the proposal digest (MFX10) |
| REBASE_REQUIRED | 409 | no | base revision moved (§21.3 T3) |
| SNAPSHOT_EXPIRED | 410 | no | retired manifest / expired lease |
| CURSOR_INVALID | 400 | no | cursor binding mismatch (DTO-01) |
| CURSOR_EXPIRED | 410 | no | cursor epoch/manifest stale (DTO-01) |
| UNSUPPORTED_CAPABILITY | 400 | no | no qualified adapter/profile, before job admission |
| BUDGET_EXHAUSTED | 400 | no | budget cannot cover a mandatory unit |
| INCOMPLETE_COVERAGE | 503 | yes | strict request, missing required target (§23.2) |
| QUOTA | 429 | yes | admission overflow (§22.3) |
| UNAVAILABLE | 503 | yes | dependency/authority unavailable |
| TIMEOUT | 504 | yes | deadline exceeded |
| CANCELLED | 409 | no | only with status CANCELLED |
| PERMANENT_FAILURE | 500 | no | internal; detail only through opaque `detail_ref` |

Warning codes (closed):
- PARTITION_TIMEOUT
- PARTITION_UNAVAILABLE
- CHANNEL_UNAVAILABLE
- CANDIDATE_UNDERFILL
- RERANK_UNAVAILABLE
- LEXICAL_ONLY
- COMPILED_VIEW_STALE
- EVIDENCE_ONLY
- TOKEN_COUNT_ESTIMATED
- INSUFFICIENT_BUDGET
- PROJECTION_PENDING
- IDEMPOTENT_REPLAY
- RESULT_TRUNCATED
- LINES_NOT_SEARCHABLE (added by CONTRACT-1237: a file was stored, but some of its lines cannot be found by search)
- SOURCE_FILE_MISSING (added by CONTRACT-1237: a hit's original file is no longer in the source folder)
- REDACTED (added by CONTRACT-1243: secret-like values in this result were replaced)

## 5. Runtime ports (Rev.5 §7.4.3; language-neutral, FROZEN_CANDIDATE)

These are Python `Protocol` signatures for lanes A and B. They are not yet code: they move to `src/cognia/contracts/ports.py` after approval.
- `Ctx` = trusted context (§3).
- Every method returns or raises the normalized errors of §4.
- Port errors: `RebaseRequired`, `StaleFence`, `IdempotencyConflict`, `PolicyDenied`, `NotFound`, `Unavailable`, `UnsupportedCapability`.

```text
AuthorityPort (Rev.5 KnowledgeRepoPort + ProjectionPort.publish_cas; single canonical authority, SQLite)
  unit_of_work(ctx: Ctx) -> UnitOfWork            # short BEGIN IMMEDIATE transaction; no LLM/human wait inside
  snapshot(ctx) -> int                            # current namespace base_revision
  read(ctx, refs: list[RefV1], cursor: str|None, limit: int) -> Page[Item]
UnitOfWork
  lookup_idempotency(scope: (actor_ref, namespace, operation), key: str) -> StoredResult|None
  record_idempotency(scope, key, request_digest: sha256, result: Result) -> None   # digest mismatch -> IdempotencyConflict
  record_capture(source: SourceVersion, raw_ref: RefV1, receipt: Receipt) -> RefV1  # T1
  stage_proposal(changeset: ChangeSet, task_fence: int) -> sha256                   # T2, no canonical mutation
  commit_cas(changeset: ChangeSet, expected_revision: int, fence: int, approval: Approval|None) -> CommitReceipt  # T3
  append_outbox(event: Event) -> int
  publish_manifest_cas(expected: str, generation: str) -> Manifest
  commit() -> None ; rollback() -> None
RawStorePort (ObjectPort)
  put(ctx, sha256: str, stream: BinaryIO, size: int) -> RefV1   # immutable; hash/size verified; no cross-namespace dedup leak
  get(ctx, ref: RefV1, byte_range: tuple[int,int]|None) -> bytes
  verify(ctx, ref: RefV1) -> str                                  # sha256
  purge(ctx, ref: RefV1, permit_ref: str) -> Receipt
ParserPort
  describe(ctx) -> CapabilityEntry
  parse(ctx, raw: RefV1, profile_id: str, cursor: str|None) -> ContentBatch   # spans + anchors + gaps + parser_fp; malformed -> quarantine
ModelProviderPort (ModelPort; localhost or in-process only)
  describe(ctx) -> CapabilityEntry
  generate(ctx, task: TaskEnvelope, output_schema: dict) -> ResultEnvelope   # caller validates schema; usage + model fingerprint
  cancel(ctx, handle: str) -> None
EmbedderPort (EmbedPort)
  describe(ctx) -> EmbeddingProfile
  embed(ctx, profile: EmbeddingProfile, texts: list[str]) -> list[list[float]]   # order/cardinality preserved; finite; bounded batch
LexicalIndexPort (LexicalSearchPort)
  query(ctx, target: PlanTarget, text: str, filters: Filters, k: int) -> Page[SearchHit]
  upsert(ctx, generation: str, units: list[IndexUnit]) -> Receipt
  delete(ctx, generation: str, unit_ids: list[str]) -> Receipt
DenseIndexPort (DenseSearchPort)
  query(ctx, target: PlanTarget, vector: list[float], profile: EmbeddingProfile, filters: Filters, k: int) -> Page[SearchHit]  # fingerprint/dimension mismatch rejected; underfill flagged
  upsert(ctx, generation: str, units: list[IndexUnit], vectors: list[list[float]]) -> Receipt
  delete(ctx, generation: str, unit_ids: list[str]) -> Receipt
SchedulerPort (no canonical mutation)
  enqueue(ctx, dag: JobDag, key: str) -> JobStatus
  lease(ctx, capabilities: list[str]) -> Lease|None        # rev5 Lease; fence increments on acquisition/revocation
  heartbeat(ctx, lease: Lease) -> Lease
  complete(ctx, lease: Lease, result_ref: RefV1) -> None   # stale fence -> StaleFence
  fail(ctx, lease: Lease, error_code: ErrorCode, retryable: bool) -> None
  cancel(ctx, job_id: str) -> JobStatus                    # precommit only; postcommit -> CONFLICT
```

## 6. Application invariants (DTO-07; NOT_RUN until implemented)

The schema accepts all of these. The application must reject them; the code to return is given in each item.
- **Target-ref kind and existence.** Check under current ACL and revocation. If the target is hidden, return NOT_FOUND.
- **UTC half-open intervals.** `valid_from < valid_to`, and an approval `expiry` must be in the future.
- **Anchors.** `end_byte > start_byte`; the slice exists in the original; `quote_hash` and `parser_fp` match.
- **Source identity.** No duplicates in compile `source_version_refs`.
- **Coverage.** `completed ⊆ required`, `missing = required − completed`, the two are disjoint, and there are no duplicates.
- **Approval binding.** The approval digest equals the proposal digest; the reviewer is independent of the author; the approval has not expired. MFX10 (AT08, X04) requires `APPROVAL_MISMATCH` and zero canonical or outbox effects when digest D1 was approved and the payload changes to D2. The contract suite checks the typed failure shape. The application oracle remains NOT_RUN.
- **Fences and CAS.** Task fence, `base_revision` CAS and idempotency digest are checked in T3.
- **Cursor binding.** The cursor is bound to actor, query, manifest and policy epoch. A mismatch returns CURSOR_INVALID; a stale cursor returns CURSOR_EXPIRED.
- **Context budget.** `max_tokens <= budget.max_tokens`.
- **Lineage.** The lineage graph is acyclic.

## 7. Open items for the lead (not decided here)

- `jsonschema` is a dependency, and `contracts/` must be packaged in the wheel (hatch `force-include`).
- The baseline generator at `D:/Engram2/workspace/_pkg/a1-cks-contracts/gen_cks_v1.py` predates the review changes. Its manifest generation step hashes the revised release files. Update the loader's manifest pin when generating a new release.
- Still NOT_RUN: the MCP SDK version, the independent reviewer pass, and the CANCELLED HTTP status (409 provisional).
