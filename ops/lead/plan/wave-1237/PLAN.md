# Wave 1237 — PLAN

Inputs: REQUIREMENTS.md (R1–R20), ANALYSIS.md, DESIGN.md (same folder). Base: cognia `dev` **d673f5c**. Merged on dev: REINDEX, FAKEPAR, CARDPAR, docs-1232, at27-orders — no lane waits for them. Not merged: RHAND, RCLI, WEBRO (1234), WIREUP (1233), wave-1238 L2 (ANALYSIS §3). All paths are relative to `cognia/`. Marks: [C] code fact, [A] assumption confirmed in the lane's red step.

## Order and waiting
A lane waits only for a lane that edits one of its files or defines a contract it uses; the file is named.

| Lane | R | Waits for (file or contract shared) |
|---|---|---|
| L1 QSTART | 1 | nothing — starts now |
| L2 REASONS | 2 | nothing — starts now (its user tests live in `tests/application/`, not under L1's `tests/kb_user/`) |
| L3 CAPTRUTH | 2 | RHAND (`src/cognia/application/evidence.py`); wave-1238 L2 (`src/cognia/storage/publish.py`, `src/cognia/application/evidence.py`); CONTRACT-1237 part 1 (`contracts/cks/v1/common.schema.json` `WarningCode`) |
| L4 ORIGIN | 2 | L3 (`src/cognia/application/evidence.py`); CONTRACT-1237 (`common#OriginV1`, see the last section); L1 (`tests/kb_user/conftest.py`, imported by `test_kb_origin.py`) |
| L5 STARTMSG | 2 | RHAND (`src/cognia/application/evidence_config.py`); RCLI (`src/cognia/cli/evidence.py`, `src/cognia/cli/main.py` subparser registration); WEBRO (`src/cognia/cli/main.py`); L1 (`tests/kb_user/conftest.py`) |
| L7 BUSYMSG | 2 | WIREUP (`src/cognia/application/wiring.py`) only |
| L6 REMOVE | 2 | L4 (`src/cognia/application/evidence.py`); L3 (`src/cognia/storage/publish.py`, `tests/storage/test_publish.py`; `published_in`); L5 (`src/cognia/cli/evidence.py`); L2 (`src/cognia/application/ingest.py`; `REASONS` rows `JOB_WAITING`, `NOT_PUBLISHED`, `explain`); L1 (`README.md`, `tests/kb_user/test_quickstart.py`, `tests/kb_user/conftest.py`) |

Parallel now: L1 ∥ L2. After their outside waits: chain A (L3 → L4) ∥ L5 ∥ L7. L6 joins after L1–L5. L7 is independent of every other lane in this wave.

Rule for all lanes: edit only the existing tests named in "Owned"; write the red test first (it must fail on d673f5c plus the lane's waits, for the stated reason), then the code. Every message test uses `==` against the template (REQUIREMENTS header).

### QSTART — lane L1: template that works and README quickstart
- **Owned:** `src/cognia/application/service.example.toml`, `README.md`, `tests/kb_user/__init__.py`, `tests/kb_user/conftest.py`, `tests/kb_user/test_setup_from_template.py`, `tests/kb_user/test_quickstart.py`
- **Does:** R1, R17 (set up, add, search, trace). DESIGN §1 Template, §8.
- **Tests:** `test_template_entry_works_with_cli_defaults` (red: template namespace `notes` ≠ CLI `local` → `_UnconfiguredFacade`); `test_readme_commands_run` (red: README has no `console` block). Guard: `test_policy_config.py:339-342` (template parses to defaults) green unedited.
- **Risk:** R=1 (template, docs, tests). **Size:** S.
- **Focused:** `pytest tests/kb_user/test_setup_from_template.py tests/kb_user/test_quickstart.py tests/application/test_policy_config.py -q`
- **Rollback:** revert the commit; no data or contract change.

### REASONS — lane L2: one cause-to-message table for add-file refusals
- **Owned:** `src/cognia/application/ingest.py`, `src/cognia/application/facade.py`, `tests/application/test_ingest.py` (add only), `tests/application/test_ingest_reasons.py`, `tests/application/test_add_file_messages.py`
- **Not owned, read-only import:** fixtures in `tests/application/test_evidence.py:131-141` (kb fixture).
- **Does:** R4, R11, R12, R13, R19: `Refused(NotFound)`, `REASONS` with nine rows (incl. `KEY_REUSED`, and `JOB_WAITING`/`NOT_PUBLISHED` for L6), `explain`, `_spell`, marker split, `FILE_MISSING`, `FILE_NOT_PLAIN`, size from `stat` on the refusal path; `facade._failure(request, code, text=None)` (`facade.py:86`), `except Refused` before `except NotFound` (145), `except IdempotencyConflict` (149) uses `KEY_REUSED`. DESIGN §1 Marker, §3.
- **Callers checked:** `qualify_import_root` callers `application/evidence.py:239` and `ingest.py` `capture_registered_file`; `_failure` callers all inside `facade.py`.
- **Green unedited:** `test_ingest.py:177` and the `pytest.raises(NotFound)` tests at 129, 157, 224, 243, 1066, 1432; `tests/application/test_evidence.py:182-188, 207-235, 238-268, 284-285`.
- **Tests:** `test_ingest_reasons.py::test_each_refusal_has_its_reason[<key>]` (code and text `==`, one case per key), `::test_every_reason_has_a_case` (meta-assert; control: a row without a case fails it), `::test_backslash_and_slash_are_one_source`; `test_add_file_messages.py` — repro M3, marker, `test_large_file_names_the_limit`, `test_reused_key_says_use_a_new_one`. Red on dev: `ImportError` for `Refused`/`REASONS`; walks: marker → `ingest.py:103` → 108 → facade 145 → `Not found.`; `a\b.txt` → `ingest.py:71` → `Not found.`; 1.6 MB → 136-137 → facade 154-156 → `Budget exhausted.`; reused key → 149 → `Conflict.`.
- **Risk:** R=2 (path-safety refusals and the facade error boundary; reviewer checks no rule loosened except `\` and `./`). **Size:** M.
- **Focused:** `pytest tests/application/test_ingest.py tests/application/test_ingest_reasons.py tests/application/test_add_file_messages.py tests/application/test_evidence.py -q`
- **Rollback:** revert; `Refused` is a `NotFound`, `_failure` without `text` is today's text.

### CAPTRUTH — lane L3: capture result and status say what is true
- **Owned:** `src/cognia/application/evidence.py`, `src/cognia/storage/publish.py`, `tests/storage/test_publish.py` (add only), `tests/application/test_capture_truth.py`
- **Does:** R5, R6: `LINES_NOT_SEARCHABLE`, `_status` pins `current(view="evidence")` itself, `Publisher.published_in`, counts from outbox rows, `committed_revision` = `event_id`; deletes the literals at `application/evidence.py:427-429`. DESIGN §2, §4.
- **Tests:** `test_status_reads_publication` (red: literal `PROJECTING`), `test_status_before_publication_is_projecting` (red: `total` 2 not 1), `test_non_utf8_lines_are_counted_in_capture_and_status` (red: `warnings == []`, 292); `test_publish.py` adds `published_in` tests (pointer moved → `NotFound`; older revision → None).
- **Risk:** R=2 (publish read path). **Size:** M.
- **Focused:** `pytest tests/application/test_capture_truth.py tests/storage/test_publish.py tests/application/test_evidence.py -q`
- **Rollback:** revert; no stored data changes.

### ORIGIN — lane L4: hit, read passage and trace name the file and lines
- **Owned:** `src/cognia/application/evidence.py`, `src/cognia/domain/anchors.py`, `tests/application/test_origin.py`, `tests/kb_user/test_kb_origin.py`
- **Does:** R16 (DESIGN §6). Schema edit is the lead's (part 2, merged as CONTRACT-1237): `origin` is allowed on search hits, on read passages, on the anchors of `context.result` and `proposal_read.result`, and as `data.origin` of a trace.
- **Lead note (2026-12-23):** set `data.origin` of a trace too; a trace whose root is a `source_version` has none. Never put `origin` in `data.ir.anchors` (that schema refuses it). `Anchor` in `domain/anchors.py` gets `origin: NotRequired[Origin]`. JSON Schema cannot compare two fields, so one test checks `line_end >= line_start` for a multi-line span.
- **Tests:** `test_origin.py` (CRLF/LF/CR, multi-line span, non-path origin → no key); `test_kb_origin.py` (exact dict; red: no `origin` key).
- **Risk:** R=2 (contract surface). **Size:** M.
- **Focused:** `pytest tests/application/test_origin.py tests/kb_user/test_kb_origin.py tests/domain/test_byte_anchors.py tests/application/test_evidence.py -q`
- **Rollback:** revert; the field is optional.

### STARTMSG — lane L5: unconfigured and broken-config messages, L items
- **Owned:** `src/cognia/application/evidence_config.py`, `src/cognia/cli/main.py` (`main()` error branches and `_cmd_doctor`; not 93-101), `src/cognia/cli/evidence.py`, `tests/cli/test_evidence.py` (line 330 text only), `tests/kb_user/test_start_messages.py`
- **Not owned, guard only:** `tests/application/test_evidence_config.py:72-100,183,228` (green unedited), `src/cognia/cli/product.py:124` (`load`/`provision` unchanged).
- **Does:** R2, R3, R18. DESIGN §1 Unconfigured (exact `UNCONFIGURED`, `retryable=True`, `_tail` cap), Broken config (kb and lab), §9. Replaces the four copies at `cli/evidence.py:113,121,143,177`. `tests/cli/test_evidence.py:330`: only `safe_message` changes; `:404-409` untouched (retryable stays True); `:291`, `:312`, `:364` untouched.
- **Tests:** `test_unconfigured_kb_says_what_to_do` and `test_unconfigured_envelope_validates[init,search,reindex]` (red: `ImportError` for `UNCONFIGURED`; schema guard with the `retryable=False` → `ContractViolation` control), `test_evidence_field_is_named_not_value` (red: message lacks `policy_epoch`), `test_service_toml_typo_is_named` (red: `error INTERNAL`), `test_doctor_exit_code`, `test_json_keeps_korean`, `test_ingest_help_text`.
- **Risk:** R=2 (owns the `main()` error boundary and the config error classification — lead decision 4). **Size:** M.
- **Focused:** `pytest tests/kb_user/test_start_messages.py tests/cli/test_evidence.py tests/application/test_evidence_config.py tests/application/test_policy_config.py -q`
- **Rollback:** revert; no stored data.

### BUSYMSG — lane L7: second start says BUSY
- **Owned:** `src/cognia/application/wiring.py` (`storage_error`, 574-583 only), `tests/cli/test_first_run.py` (rewrite 16-21; add one test; imp7 at line 7 untouched), `tests/web/test_first_run.py` (rewrite 23-34; imp7 at line 9 untouched)
- **Not owned, guard only:** `src/cognia/web/app.py:48,206-208`, `src/cognia/cli/main.py:237-247` (no edit; they already print or map `BUSY`).
- **Does:** R14, R15. DESIGN §7. The repro helper is inlined in `tests/cli/test_first_run.py` or imported read-only from `tests/storage/conftest.py` [A], so no wait on L1.
- **Tests:** `test_cli_busy_namespace_says_already_running` (exact stderr; red: `error INTERNAL: Unexpected internal error.\n`), `test_second_start_says_already_running` (child process, exact stderr, `rmtree` teardown), `test_web_busy_namespace_says_already_running` (409, exact message and action, `private-detail` absent; red: 500).
- **Risk:** R=2 (owns `wiring.py` and the busy error classification — lead decision 4). **Size:** S.
- **Focused:** `pytest tests/cli/test_first_run.py tests/web/test_first_run.py -q`
- **Rollback:** revert; restores `INTERNAL` and the imp13 tests.

### REMOVE — lane L6: unpublish, re-add, stale mark
- **Owned:** `src/cognia/application/evidence.py`, `src/cognia/storage/publish.py`, `src/cognia/storage/generation.py`, `src/cognia/application/ingest.py` (adds `EvidenceWorkflow.unpublish_source` only), `src/cognia/cli/evidence.py`, `README.md`, `tests/kb_user/test_quickstart.py`, `tests/storage/test_publish.py` (add only), `tests/application/test_source_remove.py`, `tests/kb_user/test_kb_remove.py`
- **Does:** R7–R10, R20, R17 second half. DESIGN §4 (`removed_in`), §5: `kb remove`; `LocalEvidence.unpublish`; `EvidenceWorkflow.unpublish_source`; `Publisher.unpublish_source(ctx, source, *, claim)` (ten steps, reuse of `_carry` and `_swap`); the `removed` map (`_removed`, `_removed_entry`, `_publish` carries it and omits it when empty); readers (`snapshot`, `_pinned` skip a top level without `source`; `read_pinned` `.get`); re-add identity in `publish_capture`; `SOURCE_FILE_MISSING` in `_search`; `_UnconfiguredFacade.unpublish`; README lines.
- **Callers and doubles checked:** `snapshot` (one caller, `publish.py:760`), `_snapshot_manifest` (one, 845), `_carry` signature kept (`test_publish.py:368`), `read_pinned` tests (ANALYSIS §5), `StubFacade` (no `unpublish`; not used by L6 tests).
- **Tests:** `test_kb_remove.py` (`test_remove_unpublishes_and_keeps_raw`, `test_deleted_source_is_not_silent_evidence`, `test_renamed_file_is_found_once_after_remove`; red: no `remove` subcommand, exit 2); `test_source_remove.py` (`test_remove_twice_is_not_found`, `test_remove_refused_while_job_waits`, `test_readd_same_bytes_is_found_once`, `test_readd_twice_does_not_republish`, `test_remove_crash_before_swap_writes_nothing`, status after remove `SUCCEEDED`; red: `LocalEvidence` has no `unpublish`); `test_publish.py` adds: manifest without `removed` is byte-identical to today's (control for "key omitted when empty"), a removal generation is skipped by `snapshot`/`_pinned`. Guard: `test_publish.py:1635` green unedited.
- **Risk:** R=2 (deletion and publish paths). **Size:** L.
- **Focused:** `pytest tests/application/test_source_remove.py tests/kb_user/test_kb_remove.py tests/kb_user/test_quickstart.py tests/storage/test_publish.py tests/storage/test_generation.py tests/application/test_capture_truth.py tests/application/test_ingest.py tests/cli/test_evidence.py -q`
- **Rollback:** revert the commit. Generations written by `remove` stay readable only with the new reader, so before reverting, the operator re-adds each removed source (R20 path: `kb ingest` of the same file with a new key), which writes a normal generation without that source's `removed` entry; once no current manifest carries `removed`, the revert is safe. [A] the lane writes this as one paragraph in its PR.

## File-disjointness check
| File | Owners in order |
|---|---|
| `application/evidence.py` | L3 → L4 → L6 |
| `storage/publish.py`, `tests/storage/test_publish.py` | L3 → L6 |
| `cli/evidence.py` | L5 → L6 |
| `application/ingest.py` | L2 → L6 |
| `README.md`, `tests/kb_user/test_quickstart.py` | L1 → L6 |
| `tests/kb_user/conftest.py` | L1 (others import it read-only: L4, L5, L6) |
| `application/wiring.py`, `tests/cli/test_first_run.py`, `tests/web/test_first_run.py` | L7 only |
| `application/evidence_config.py`, `cli/main.py`, `tests/cli/test_evidence.py`, `tests/kb_user/test_start_messages.py` | L5 only |
| `application/facade.py`, `test_ingest.py`, `test_ingest_reasons.py`, `tests/application/test_add_file_messages.py` | L2 only |
| `domain/anchors.py`, `test_origin.py`, `tests/kb_user/test_kb_origin.py` | L4 only |
| `storage/generation.py`, `test_source_remove.py`, `tests/kb_user/test_kb_remove.py` | L6 only |
| `test_capture_truth.py` | L3 only |

Lanes that may run at the same time (L1 ∥ L2; L3/L4 ∥ L5 ∥ L7) share no row. Every pinned test has one owner (ANALYSIS §5). Other waves' new test files (`test_evidence_read.py`, `test_kb_read.py`, `test_knowledge_evidence.py`) are not owned here.

## Requirement → lane
R1, R17 L1 (R17 grows in L6) · R4, R11, R12, R13, R19 L2 · R5, R6 L3 · R16 L4 · R2, R3, R18 L5 · R14, R15 L7 · R7–R10, R20 L6.

## Contract request for the lead (CONTRACT-1237)
Done by the lead as one commit (one suite) before L3. Part 1: `WarningCode` + `LINES_NOT_SEARCHABLE`, `SOURCE_FILE_MISSING`. Part 2: `common#OriginV1` `{root_id, relative_path, line_start, line_end}`, optional at three result places: `anchors[].origin` of search hits (`search.result#SearchHitV1_2`) and of read passages (`common#AnchorV1_2`), and `data.origin` of a trace (the trace result has no anchors). `correct.request#AnchorV1_1` accepts it back, information only. `rev5_base` stays equal to the design package (`test_rev5_base_schema_is_identical_to_extracted_package_schema`), so the earlier text "optional `Anchor.origin` in `rev5_base.schema.json`" is replaced by this. L4 adds `origin: NotRequired[Origin]` to `domain/anchors.py::Anchor`; a trace whose root is a `source_version` has no `origin`. No error code in CKS or lab `ERROR_CODES`.

## Open decisions (recommendation in brackets)
1. Approve CONTRACT-1237 parts 1 and 2 [yes; fallback: a shared `OriginV1` on hit and read data].
2. README and quickstart test owned by lanes (L1, then L6), not a docs-only commit [yes].
3. Second start uses the existing lab code `BUSY`, rewriting the two `imp13` tests (L7) [yes].
4. Remove while a capture job waits → `CONFLICT` naming the job [yes].
5. Marker is a documented plain file, not `kb init` [yes].
6. Broken config on `kb` commands keeps the pinned `UNAVAILABLE` JSON shape and adds the cause [yes; `test_evidence_config.py:72-100` unedited].

Settled by the lead, not open: unconfigured stays `UNAVAILABLE` with `retryable` true (decision 1); removal reuses the publish order and job rows (decision 2); re-add of unchanged bytes republishes (decision 3).

## Not run
Nothing was executed: no pytest, Pyright or git (`git -C` refused; the package folder is not a repo; the base was read from `.git/logs/refs/heads/dev`). Every "red today" claim is a hand-walk of the code at d673f5c plus the lead's host run of the audit repros on 828c27e. Each [A] is confirmed by its lane in the red step.
