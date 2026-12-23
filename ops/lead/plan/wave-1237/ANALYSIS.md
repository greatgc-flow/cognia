# Wave 1237 — ANALYSIS

Marks: **[M]** measured by the lead on the host (audit repro run on 828c27e), **[C]** read in the code for this package at cognia `dev` **d673f5c** (last entry of `.git/logs/refs/heads/dev`), **[A]** assumption for the lane's red step to confirm. Nothing in this package was run: no pytest, Pyright or git (`git -C` is refused by the tool policy, and the package folder is not a repo; the head was read from the reflog). Line numbers below are at d673f5c.

**Merged on dev [C]:** REINDEX (1232: `cli/evidence.py` `reindex` 26-27 and `_reindex` 132-182, `legacy_paths`), FAKEPAR 64011a4, CARDPAR 264db82, docs-1232 61fb6a5, at27-orders 7931ba1. **Not merged [C]:** RHAND, RCLI and WEBRO (1234), WIREUP (1233; `wiring.py` has no `runtime_damage`) and wave-1238 L2. A wait in PLAN names only lanes in the second list or lanes of this package.

## 0. Score findings and how each is closed

### Round 2 (`wave-1237-score/wave-1237-rescore.md`, 78)
| # | Finding | Closed in |
|---|---|---|
| 1 | DESIGN §1 set `retryable=False` on `UNAVAILABLE`, which `Error.allOf` forbids | §2 first bullet (schema fact with lines); DESIGN §1 Unconfigured (`retryable=True`, exact `UNCONFIGURED` template ending "Waiting or retrying will not help until this is set up."); REQUIREMENTS R2 (`cks.validate` test plus the `retryable=False` control); §5 rows 330 and 404-409; PLAN decision 6 deleted |
| 2 | `unpublish_source` had no signature, lease or crash story; "re-ingest restores it" was false | DESIGN §5 Publication (signature, ten steps, crash points, races, the `removed` map, readers); §1 M2 row (`new_revision` fact); §6 decision 4 corrected; PLAN L6 rollback |
| 3 | No requirement that a removed source can come back | REQUIREMENTS R20; DESIGN §5 Re-add; PLAN L6 tests |
| 4 | R2 acceptance contradicted itself (retryable false vs schema) | REQUIREMENTS R2 (one rule: `retryable` true, exact text, validated envelope) |
| 5 | ANALYSIS stated the `Error` rule wrong and missed the `new_revision` fact | §2 first bullet; §1 M2 row |
| 6 | The lane owning `wiring.py` and the `main()` error boundary was R=1 | PLAN L5 STARTMSG R=2 and new L7 BUSYMSG R=2 |
| 7 | L2 waited for L1's conftest | PLAN L2: its user tests move to `tests/application/test_add_file_messages.py`, which imports fixtures read-only from `tests/application/test_evidence.py`; no wait |
| 8 | `storage_error` and the imp13 tests should be a lane that waits for WIREUP only | PLAN L7 BUSYMSG (owns `application/wiring.py`, `tests/cli/test_first_run.py`, `tests/web/test_first_run.py`; waits for WIREUP on `wiring.py`); L5 no longer waits for WIREUP |
| 9 | R12 said "not `Not found.`" instead of exact text | REQUIREMENTS R12 (each `REASONS` key asserted with `==` on code and template, plus a meta-assert over the keys), R13, R14 and R19 exact; DESIGN §10 |

### Round 1 (kept for reference; closed in the previous revision)
| # | Finding | Closed in |
|---|---|---|
| 1 | REINDEX merged; one constant for all four copies | §3 owners; DESIGN §1 replaces `cli/evidence.py:113,121,143,177` |
| 2 | `STORAGE_BUSY` not in lab `ERROR_CODES` | existing lab code `BUSY` (§2, DESIGN §7) |
| 3 | `Refused("JOB_WAITING")` needs a `REASONS` row | DESIGN §3 (row owned by L2, raised by L6) |
| 4 | `_failure` is a module function; `except Refused` before `except NotFound` | DESIGN §3 Facade |
| 5 | status read the empty snapshot | DESIGN §4 |
| 6 | quickstart `--mode fts` invalid | **wrong**, §1a |
| 7 | duplicate lane numbers, stale waits | PLAN L1-L7 |
| 8 | `self._config.import_roots` does not exist | DESIGN §5 uses `self._root()` |

### 1a. Round-1 finding 6 is wrong (evidence)
- [C] `cli/evidence.py:43`: `search.add_argument("--mode", choices=("exact", "fts"), default="fts")`.
- [C] `cli/evidence.py:63` (`_payload`): `"mode": "lexical" if args.mode == "fts" else "exact"`.
- [C] `application/evidence.py:310` checks the payload mode (`lexical`/`exact`), never the CLI word.
- [M] the audit's M1 repro called `kb(..., "search", "watermark", "--mode", "fts")` and reached search.

## 1. What the audit says, checked against code
| Finding | Fact |
|---|---|
| H1 | [M] copying the template does not work. [C] template has `namespace = "notes"`; CLI `--namespace` default `local`; `open_evidence` (`application/evidence.py:72-76`) returns None unless `config.service_root == data_root.resolve()` → `cli/evidence.open_evidence` (125-129) → `_UnconfiguredFacade` (110-122): `init` (111-114) and `dispatch` (119-122) return `_failure(..., "UNAVAILABLE", "No evidence facade is configured.", retryable=True)` (`_failure` 104-107); `legacy_paths` returns None (116-117) and `_reindex` repeats the text at 142-144 and 176-178. [C] `.cognia-root` (`ingest._ROOT_MARKER`, `ingest.py:45`) is only read; in `qualify_import_root` (92-110) a missing marker raises `FileNotFoundError` at 103 and the `except (OSError, RuntimeError, ValueError)` at 108 makes it `NotFound("Source not found.")`; `Facade.execute` maps it at `facade.py:145` to `_failure(request, "NOT_FOUND")`, text built from the code (`facade.py:99`) → `Not found.` |
| H1 (config) | [C] `evidence_config.load` (133-144) returns None for `INVALID_CONFIG_SYNTAX`; `provision` (147-164) swallows bare `ValueError` from `_entry` (105-130). Pinned: `tests/application/test_evidence_config.py:72-100` (`test_e2_unusable_service_configuration_is_unavailable`) expects exit 1, empty stderr, `UNAVAILABLE` JSON. |
| H2 | [M] cp949 / UTF-16 accepted, no warning, no hits. [C] `compiler/spans.py` marks a non-UTF-8 line `pending`; `evidence_config.render` indexes only `disposition == "text"`; `_capture` returns `ACCEPTED` with no warnings (`application/evidence.py:292`). |
| M1 | [M] status never reaches `SUCCEEDED`. [C] `_status` (`application/evidence.py:406-430`) returns literals at 427-429; status gets `context["snapshot"] == "evidence-empty"` (`_EMPTY_SNAPSHOT`, line 44). |
| M2 | [M] deleted file still found, renamed file found twice. [C] sources keyed by `origin_key = relative_path` (`ingest.py:139`); nothing unpublishes; `Publisher._carry` (`storage/publish.py:754-775`) copies every earlier artifact except the same source id (767), a suppressed ref (768) or a higher revision of the same id ("superseded", 765-766). **Same bytes again do not republish [C]:** `CaptureStore.plan_capture` (`storage/capture.py:288`) gives `new_revision=changed` for a known source (306), `persist_capture` returns early when `not plan.new_revision` (310), so `ingest.py:172` (`if plan.new_revision:`) appends no outbox row; and `Publisher.publish_capture` (609-656) returns reason `"published"` when the current generation already lists that digest (`_published`, 550-556; check at 652-653). So once a source is unpublished, an unchanged re-ingest is a no-op unless the publication identity changes — this is why R20 exists. |
| M3 | [M] `\`, `.\`, absolute path, >1 MiB fail with `Not found.` / `Budget exhausted.`. [C] `_check_source` (`ingest.py:61-89`) refuses `\`, `:`, `.`, `..`, empty parts, reserved names; `capture_registered_file` raises `ValueError("BUDGET_EXHAUSTED")` (135-137); `facade.py:154-156` maps it with text from the code. |
| M4 | [M] second start and typo'd `service.toml` give `error INTERNAL: Unexpected internal error.` [C] `wiring.storage_error` (`wiring.py:574-583`) maps `NamespaceBusy` to `INTERNAL`; pinned by `tests/cli/test_first_run.py:16-21` (`test_imp13_cli_busy_namespace_keeps_generic_error`, exact stderr `"error INTERNAL: Unexpected internal error.\n"`) and `tests/web/test_first_run.py:23-34` (`test_imp13_web_busy_namespace_keeps_generic_error`, 500 `INTERNAL`, `private-detail` absent). [C] `cli/main.py:237-247`: `except (LabError, NotFound)` → `storage_error` for `NotFound`, `redact_info`, print `f"error {i.code}: {i.message}"` plus `"\n  -> {i.action}"`, return 1; `except Exception` → `error INTERNAL`. `read_service_document` (`wiring.py:586-595`) raises `PolicyConfigError("INVALID_CONFIG_SYNTAX", ...)`, which no branch of `main()` handles. For `kb` commands a non-syntax `PolicyConfigError` falls into `cli/evidence.run`'s `except Exception` (213-216) → `PERMANENT_FAILURE`. |
| M5 | [M] hits and traces show only hashes and byte offsets. [C] `Anchor` = source ref, `start_byte`, `end_byte`, `quote_hash`, `parser_fp`; hits carry `"anchors": [hit.anchor]` (`application/evidence.py:335`); `legacy_paths` already reads `resolve_source(ctx, ref).origin.key` but nothing returns it. |
| L1,L3,L4,L5 | [C] `_cmd_doctor` (`cli/main.py:56`) returns 0 on both paths (60, 66); `cli/evidence.py:212` prints `json.dumps(result, allow_nan=False)` (ASCII escapes); ingest arguments (31-33) have no help; `README.md` has no commands. |

## 2. Contract facts that shape the design
- [C] **`Error` (`cognia/contracts/cks/v1/common.schema.json:206-251`).** Its `allOf` (220-225) says: when `code` is `UNAVAILABLE`, `QUOTA`, `TIMEOUT` or `INCOMPLETE_COVERAGE`, `retryable` is `const true`. `operations.json:89-91` lists `UNAVAILABLE` as retryable. So an unconfigured result **must** carry `retryable: true`; `False` fails `cks.validate("envelope.result", …)`, and `cli/evidence.run` would then print `PERMANENT_FAILURE` (213-216). Lead decision 1 keeps `UNAVAILABLE`/true; the text says waiting does not help. `Error.safe_message` maxLength 2048.
- [C] `cks.validate(name, instance)` (`src/cognia/contracts/cks.py:280`), `validate_request` (284), `validate_result` (288); a failure raises `cks.ContractViolation` (a `ValueError`, line 41). `_dispatch` validates `reindex`/`init` results with `cks.validate("envelope.result", …)` (190, 194) and other operations with `validate_result(operation, result)` (204).
- [C] `Warning` = `{code, ref, safe_message?≤512}`; the `WarningCode` enum is closed. `JobCounts`, `committed_revision` (integer ≥0 or null), `searchable_snapshot` (`OpaqueId` or null) fit M1 with no contract change (`common.schema.json:418-494`).
- [C] Search: `top_k` maximum 100 (`search.request.schema.json:103-106`), `hits` maxItems 100 (`search.result.schema.json:187`). This bounds the stale-mark `lstat` calls (DESIGN §5).
- [C] `Anchor` has `additionalProperties:false` → `origin` needs contract part 2.
- [C] Lab `ERROR_CODES` (`contracts/lab.py:394-404`) already contains `BUSY`; `web/app.py:48` `_STATUS["BUSY"] = 409`; `qw2_compare.py:609` already raises `BUSY` for "already active for this data root".

## 3. Owners and queue at d673f5c
| File | Owner now | Consequence for 1237 |
|---|---|---|
| `application/evidence.py`, `evidence_config.py`, `guard.py` | 1234 **RHAND** (not merged) | L3, L5 wait for RHAND (L4, L6 follow L3) |
| `cli/evidence.py`, new `tests/cli/test_kb_read.py` | 1234 **RCLI** (not merged) | L5 waits for RCLI; L6 follows L5 |
| `cli/main.py` 93-101 (`_cmd_web`), `web/server.py`, `web/knowledge.py` | 1234 **WEBRO** (not merged) | L5 (edits `main()` and `_cmd_doctor`, not 93-101) waits for WEBRO |
| `application/wiring.py` | 1233 **WIREUP** (not merged) | **only L7** touches it and waits for WIREUP |
| `storage/publish.py`, `application/evidence.py` | wave-1238 **L2** (after RHAND) | L3 waits for 1238 L2 |
| REINDEX code and tests | merged [C] | no wait; its copies of the text are replaced by L5 |
| `application/ingest.py`, `application/facade.py`, `service.example.toml`, `README.md`, `tests/application/test_ingest.py` | nobody | L1, L2 start now |

## 4. M4 open handle: test artifact, not a leak in `wiring.py`
- [C] `_Jobs.close()` = `super().close()` then `self._ownership.close()` (`wiring.py:309-314`); `build_service` moves the claim into `service.store._ownership` (671).
- [C] The repro calls `first.store._ownership.close()`, leaving the job store connection open → Windows cannot delete the folder. The second start runs in a child process.
- Fix the test (`first.store.close()`, R15, lane L7). [A] the host confirms `shutil.rmtree`; if not, L7 reports before touching `wiring.py` code beyond `storage_error`.

## 5. Impact: callers, test doubles and tests that pin what changes [C]
| Pin / caller | File:line | Treatment |
|---|---|---|
| unconfigured doctor dict, `retryable True` | `tests/cli/test_evidence.py:324-332` `test_cli_unconfigured_facade_is_unavailable`, dict at 330 | L5 changes **only the `safe_message`** in the dict to `UNCONFIGURED.format(...)`; `retryable` stays True |
| reindex unconfigured `retryable True` | `tests/cli/test_evidence.py:404-409` `test_cli_reindex_unconfigured_is_unavailable` | **unaffected** (asserts code and `retryable`, both unchanged) |
| reindex `None` after capture | `tests/cli/test_evidence.py:364` | unaffected |
| unconfigured `init` | `tests/cli/test_evidence.py:291`, `:312` | unaffected (code, request id, no file) |
| bad service config shape | `tests/application/test_evidence_config.py:72-100`, `183`, `228` | stay green unedited |
| busy → exact `error INTERNAL` stderr | `tests/cli/test_first_run.py:16-21` (imp13; imp7 at line 7 untouched) | **L7** rewrites to the exact `BUSY` stderr |
| web busy → 500 `INTERNAL` | `tests/web/test_first_run.py:23-34` (imp7 at line 9 untouched) | **L7** rewrites to 409 `BUSY` |
| `wiring.storage_error` callers | `cli/main.py:237-247`, `web/app.py:206-208`, `wiring.py:666` | no edit; they pass the new `ErrorInfo` through |
| `^Source not found\.$` | `tests/application/test_ingest.py:177` | stays |
| `pytest.raises(NotFound)` | `test_ingest.py:129,157,224,243,1066,1432` | `Refused` is a `NotFound` → green |
| marker cases → `NOT_FOUND` | `tests/application/test_evidence.py:207-235`, `238-268`, `182-188` | green (`ROOT_UNMARKED` → `NOT_FOUND`) |
| mocks of `_check_component`/`_check_source` | `tests/application/test_evidence.py:284-285` | signatures unchanged |
| kb fixture used by L2's and L6's new tests | `tests/application/test_evidence.py:131-141`, helper `legacy_source_ids` 815-830 | imported read-only, never edited |
| `_carry` returns a dict | `tests/storage/test_publish.py:368` (`observe_carry`) | L6 keeps `_carry`'s signature and return type |
| `publish_capture` "published" skips the claim (no state file) | `tests/storage/test_publish.py:1635` `test_publish_capture_published_generation_skips_claim` | **guard for R20**: `_removed_entry` returns None when `not _managed_exists(root / _STATE)`, so the test stays green unedited |
| `read_pinned` / `snapshot` callers | `test_publish.py:454,613,745,1077-1097,1285-1292,1406`; `tests/storage/test_generation.py:185-188`; `tests/application/test_ingest.py:630,1443-1444`; `tests/application/test_evidence.py:474` | removal manifests have no own `source`; readers skip them (DESIGN §5 Readers). Existing manifests are unchanged, so these stay green |
| `Publisher` test doubles | `StubFacade` in `tests/cli/test_evidence.py` | gets no `unpublish`; `kb remove` with a stub that lacks it is not tested (L6 tests use the real facade) |
| `ValueError("BUDGET_EXHAUSTED")` | `test_guard.py:227`, `test_policy_config.py:256-258,381,416` | untouched (guard budgets) |
| template parses to defaults | `test_policy_config.py:339-342` | entry stays commented |
| `PROJECTING`, `"total": 2`, `Conflict.` | no test (grep) | free |

Search patterns over `tests/`: `No evidence facade is configured|Not found\.|Budget exhausted|Unexpected internal error|Conflict\.|PROJECTING|"total": 2|INVALID_CONFIG_SYNTAX|NamespaceBusy|BUDGET_EXHAUSTED|_check_source|_check_component|qualify_import_root|\.cognia-root|_UnconfiguredFacade|searchable_snapshot|read_pinned|_carry|publish_capture|retryable`.

## 6. Decisions and why
1. **Marker (H1).** Plain documented file plus an error that names it; `kb init` stays a stub (`tests/cli/test_evidence.py:291`).
2. **H2 = warn.** Decoding legacy pages would change anchors and could put wrong text under a true hash.
3. **Status from stored facts (M1).** `evidence_generation.event_id` is an integer publication order (`publish.py:809-812`) that fits `committed_revision`.
4. **Remove = next generation without the source (M2), re-add through a changed identity (R20).** `_carry` already drops the same source id, so a removal generation reuses `_carry` and `_swap` as they are (DESIGN §5). **Correction of round 2:** a plain re-ingest does **not** restore a removed source — same bytes give no new revision and no outbox row, and `publish_capture` reports `"published"` (§1 M2). R20 closes this the way REINDEX forces a republish: it adds a fact to the publication identity (`_LEXICAL_INDEX_VERSION`, `publish.py:38`, used at 645-646), here the removal's order, so the digest changes once. Rejected: `deny_suppression` (`storage/deny.py:78-154`), which keeps an identity suppressed "even if that identity is ingested later" (deny.py:333); a new job table (lead decision 2: no second mechanism).
5. **Waiting job (M2).** Refuse with `CONFLICT` naming the job; cancel or tombstone would add job state.
6. **Origin in `Anchor` (M5).** Fallback if refused: one shared `OriginV1` on hit and read data.
7. **Busy (M4a).** Reuse lab `BUSY` (§2).
8. **Broken config on kb commands.** Keep the pinned `UNAVAILABLE` shape and put the cause in the message; changing `load`/`provision` to raise would change `cli/product.py:124` (unowned) — rejected.
9. **Unconfigured stays retryable (lead decision 1).** The schema requires it (§2); the text carries "Waiting or retrying will not help until this is set up." so a person is not misled, and an automatic client is bounded by its own retry budget.
