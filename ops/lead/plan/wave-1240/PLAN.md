# Wave 1240 — PLAN

Base: cognia `dev` with 1238 ORDER merged (REQUIREMENTS, Base). Each lane branches from `dev` when it starts. Expected numbers are hand-derived (DESIGN §10); nothing was run.

Focused command form (`<form>`; WT = the lane worktree):
`PYTHONPATH=<WT>/src D:/Engram2/workspace/cognia/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> <files>`

Fixtures: `Lab`/`lab`/`inputs` (`tests/storage/test_publish.py:48-112`), `_commit` (`tests/storage/test_generation.py:19`), `config`/`kb` (`tests/application/test_evidence.py`). Counters are monkeypatch wrappers that call through: `publish._file`, `publish.file_digest`, `publish._private`, `publish._windows_handle`, `evidence._existing_database`, the Lab `visible_refs`, `ctypes.WinDLL`. Handle tests are `nt`-only (Windows is the only supported host). Red tests assert the S=3 value and the S=30 − S=3 slope; where w may vary (ACL), only the slope plus the value at w=3.

## Lane table and order

All lanes are **R=2** (each touches integrity, reparse handling, visibility or core state). Sizes are source + test lines [A].

| # | Lane | Starts | Waits for | Size |
|---|---|---|---|---|
| L1 | WINAPI | **now** | — | 60 + 60 |
| L2 | VISBATCH (with the pin renewal) | **now** | — | 120 + 180 |
| L3 | CARRY (with `suppressed_many`) | **now** | — | 90 + 180 |
| L4 | SCOPE (Windows) | round 2 | `_win32.py` (L1); search loops (L2) | 120 + 140 |
| L5 | DOCTOR | round 2 | `evidence.py` (L2) | 70 + 100 |
| L6 | STAMP | round 3 | scope (L4); `evidence.py` (L5); `lexical_stat` (L3) | 80 + 120 |
| — | 1237 CAPTRUTH → ORIGIN → REMOVE; 1239 SEMPUB after CAPTRUTH | after L6 | rebase table below | — |
| **Gate** | lead measurement | after L6 | — | — |
| L7 | INDEX | gate + after 1237 REMOVE and 1239 SEMPUB | `publish.py`, `generation.py` | 120 + 150 |
| L8 | RANKIDX | after L7 | `publish.py`, `catalogue.py` (L7) | 110 + 120 |
| L9 | LEDGER | gate + after 1237 REMOVE | `generation.py`, `publish.py` | 90 + 100 |
| L10 | LEDGERREAD | after L9 | `publish.py`, `generation.py` (L9) | 60 + 80 |

**Ownership of `publish.py` is by function**, so lanes of one round merge without a conflict; the merge queue runs the full suite on the merged result:

| Lane | Functions |
|---|---|
| L2 | `_visible_set` (new), `search_pinned`, `_search_ranked`, `_partial_tier` |
| L3 | `_carry`, `_manifest` |
| L4 | `_windows_handle`, `_qualified_path`, `_staged`, `_verified_and_intact`, `_SCOPE`/`_Scope` (new), and the one line per search entry that opens the scope |
| L5 | `damaged_pinned` (new) |
| L6 | stat check, `select=`, `_reopened` (after all of the above) |

**Order:** (L1 ∥ L2 ∥ L3) → (L4 ∥ L5) → L6 → 1237 CAPTRUTH → (ORIGIN ∥ 1239 SEMPUB) → REMOVE → gate → L7 …. DOCTOR lands before STAMP, so when search stops hashing off-page and wiki/dense files (F3, F4) the command that names them already exists.

**Gate (lead decision 9, sharpened).** After L6 the lead runs `_pkg/tools/bench/kb_scale.py 1000 100 profile` and once `kb_scale.py 10000 1000 profile`. L7–L10 are built when search takes 3 s or more at 1,000 files, or 10 s or more at 10,000 files; otherwise they wait for an owner need. Until L7 the search cost stays linear: 2S + 21 handles and 2S + 12 ACL reads or fewer per search (S = searched sources), which is 2,021 handles at 1,000 and 20,021 at 10,000; with L7 it is 26 at every size. Times in this package are estimates [A] until that run.

### 1237 order change (D6)

| 1237 lane | Old slot | New slot | Rebases on these 1240 hunks |
|---|---|---|---|
| QSTART, REASONS | parallel | unchanged (parallel with L1–L3 if files are disjoint) | — |
| CAPTRUTH | before 1240 | after L6 | `publish.py`: `_visible_set` + search loops (L2), `_SCOPE`/`_Scope` in `_qualified_path`/`_staged` (L4), renewal in the loops (L2), `_carry` + `_manifest` (L3), `damaged_pinned` (L5), stat check + `select=` (L6). `evidence.py`: `visible` → `resolve_sources` (L2), `_health`/`_doctor`/`_capabilities` (L5), `_search_hits` `select` (L6) |
| ORIGIN | before 1240 | after CAPTRUTH | `evidence.py` `visible` origins filled from `resolve_sources` (L2); `_search_hits` `select` (L6); `capture.py` `resolve_sources` (L2) |
| REMOVE | before 1240 | after ORIGIN, before L7/L9 | `generation.py` `suppressed_many` (L3); `_carry` metadata-only loop (L3). Must keep R1 (no carried-file read) |

### Handle and open acceptance (lead decision 4)

| Lane | Ingest handles per `_carry` (S=3/30) | Search handles per `search_pinned` (S=3/30) | Other opens |
|---|---|---|---|
| today | 132 / 1806 | 232 / 2176 | `capture.sqlite` per `kb search` 5 / 32 |
| L2 VISBATCH | unchanged | unchanged (Lab) | `capture.sqlite` 2 / 2 — `test_visible_opens_capture_once` |
| L4 SCOPE | unchanged | **32 / 167** — `test_search_handles[S]` | — |
| L3 CARRY | **8 / 8** — `test_carry_handles_constant[S]` | unchanged | — |
| L6 STAMP | 8 / 8 | **27 / 81** — `test_search_handles[S]` updated | — |
| L7 INDEX | 8 / 8 after backfill (U_c = 0) | **26 / 26** — `test_search_handles[S]` updated | catalogue 1 open per search |

Rule: a lane that changes a column asserts the new value at S=3 and the slope; every later lane keeps the previous lane's test green or replaces its value in the same diff.

### WINAPI — lane L1: ctypes set-up once per process

- **Owned:** `src/cognia/storage/_win32.py` (new), `src/cognia/storage/_ownership.py`, `tests/storage/test_win32_cache.py` (new).
- **Depends on:** nothing. **Parallel with:** L2, L3. **Risk:** R=2 (ACL check path).
- **Work:** `kernel32()`, `advapi32()`, argtypes and `process_sid()` built once under a `threading.Lock`; SID cached only on success; `_windows_private` still reads the ACL on every call.
- **Red tests** (skip off `nt`):
  - `test_private_builds_no_dll_after_warmup`: 100 calls → 0 `WinDLL`. **Today fails:** `200 == 0` (`_ownership.py:44-45` builds 2 per call).
  - `test_process_sid_cached`: **today fails:** `ModuleNotFoundError: cognia.storage._win32`.
- **Controls:** `test_private_reads_acl_each_call` (S4); `test_private_storage.py`; `test_namespace.py`.
- **Command:** `<form> tests/storage/test_win32_cache.py tests/storage/test_private_storage.py tests/storage/test_namespace.py`
- **Rollback:** revert; no data change.

### VISBATCH — lane L2: one visibility call per phase, and the pin is renewed per opened source

- **Owned:** `src/cognia/storage/publish.py` (`_visible_set`; visibility in `search_pinned` 1019-1045 and `_search_ranked` 939-1005; pin renewal in the same loops and in `_partial_tier` 881-925), `src/cognia/application/evidence.py` (`_publisher.visible` 226-239), `src/cognia/storage/capture.py` (`resolve_sources`), `tests/storage/test_publish_rank.py` (rewrite lines 52-65 only), `tests/storage/test_visibility_batch.py` (new), `tests/storage/test_renew.py` (new), `tests/application/test_search_scale.py` (new).
- **Depends on:** nothing. **Parallel with:** L1, L3 (CARRY edits other functions of `publish.py`). **Risk:** R=2 (visibility).
- **Red tests:**
  - `test_search_visibility_calls_bounded[3|30]` (both paths): Lab `visible` calls = 2. **Today fails:** 5 / 32.
  - `test_visible_opens_capture_once[3|30]` (U): `_existing_database` calls = 1. **Today fails:** 3 / 30 (`evidence.py:233`).
  - `test_resolve_sources_equals_per_ref` (U, 1,000 refs, mixed kinds and namespaces): equals `{r: resolve_source(r)}` minus raising refs; 3 SELECTs. **Today fails:** `AttributeError`.
  - `test_long_scan_renews_pin[rank|ranked]`: 90 sources, clock +1 s per `_staged` → `stale is False`, all hits. **Today fails:** `stale is True` (1038-1039; 985-986).
- **Test rewrite:** `test_publish_rank.py:52-65` patches `reader._visible` (drop S1 once `state["revoked"]`) instead of `reader._allowed`; `watching(root, key)` unchanged. Green on dev (`_allowed` calls `self._visible`, 540) and after; without it the test fails at line 70 after L2.
- **Controls:** `test_hidden_source_never_opened`, `test_revoked_during_scan_dropped`, `test_epoch_change_mid_scan_hides_all` (new, green today); `test_generation.py:130`; `test_publish.py:699-758`; `test_publish_rank.py`; `test_evidence.py:747-754`.
- **Pin controls:** `test_pin_expired_inside_source_is_stale` (clock jump > TTL → stale, green today); `test_publish.py:649, 863-906`; `test_publish_rank.py`.
- **Command:** `<form> tests/storage/test_renew.py tests/storage/test_visibility_batch.py tests/application/test_search_scale.py tests/storage/test_publish_rank.py tests/storage/test_publish.py tests/storage/test_generation.py tests/application/test_evidence.py`
- **Rollback:** revert; no data change.

### CARRY — lane L3: carry without reading carried files, with one batched suppression lookup

- **Owned:** `src/cognia/storage/publish.py` (`_carry` 771-792, `_manifest` 439-450), `src/cognia/storage/generation.py` (`suppressed_many`), `tests/storage/test_suppressed_many.py` (new), `tests/storage/test_carry_counts.py` (new), `tests/storage/test_generation.py` (rewrite 238-249 only, D1).
- **Depends on:** nothing (its functions of `publish.py` are not edited by L2 or L4). **Parallel with:** L1, L2. **Risk:** R=2 (integrity, MFX23).
- **Red tests:**
  - `test_suppressed_many_equals_per_ref`: random lineage, denies at depth 0/1/2, 450 refs → equals `{r : suppressed(r)}`, 3 statements. **Today fails:** `AttributeError`.
  - `test_carry_opens_no_carried_file[3|30]`: `_file` 0, `file_digest` 0, ACL reads under `root/projections` 0. **Today fails:** 6 / 87, 6 / 87, 4 / 58.
  - `test_carry_handles_constant[3|30]` (nt): 8 / 8. **Today fails:** 132 / 1806.
  - `test_carry_sql_statements_equal[3|30]`. **Today fails:** 2 vs 29 `suppressed` statements (784).
  - `test_lexical_stat_recorded`: manifest `lexical_stat == [st_size, st_mtime_ns]`. **Today fails:** `KeyError`.
  - Rewrite of `test_generation.py:238` as `test_imp8_mfx23_damaged_carried_placement_reported_missing`: assert A's stat differs from its `lexical_stat` (F17 guard), publish swaps, search lists A in `missing`. **Today fails:** `assert result.swapped` (carry hash, 789).
- **Controls:** `test_generation.py:138-191` (R3); `test_publish.py:223-312`.
- **Command:** `<form> tests/storage/test_suppressed_many.py tests/storage/test_carry_counts.py tests/storage/test_generation.py tests/storage/test_publish.py tests/application/test_evidence.py`
- **Rollback:** revert; older code ignores `lexical_stat`.

### SCOPE — lane L4: hold the folder chain for one search (Windows)

- **Owned:** `src/cognia/storage/publish.py` (`_SCOPE` ContextVar, `_Scope`, scope reads in `_qualified_path`/`_staged`/`_verified_and_intact`, `_windows_handle` → `_win32.kernel32()`), `tests/storage/test_scope.py` (new).
- **Depends on:** `_win32.py` (L1), the search loops of `publish.py` (L2). **Parallel with:** L5. **Risk:** R=2 (reparse/ACL).
- **Red tests:**
  - `test_search_qualifies_shared_folders_once[3|30]` (both paths): ACL reads 18 / 72; root, ancestors, marker, state files, `projections` 1 each. **Today fails:** 54 / 378.
  - `test_search_handles[3|30]` (nt): 32 / 167. **Today fails:** 232 / 2176.
  - `test_handle_builds_no_dll_after_warmup` (nt): 0. **Today fails:** 100 (`publish.py:242`).
- **Controls:** `test_scope_holds_ancestors` (nt: rename of a held ancestor fails mid-call), `test_scope_refuses_reparse_child` (nt: junction at `projections/<key>` → missing, never read), `test_scope_memo_is_per_call` (S4), `test_scope_lazy_with_patched_openers` (`test_publish.py:1250-1292` style), `test_private_storage.py`, `test_namespace.py`, `test_publish.py`, `test_publish_rank.py`, `test_commit.py`.
- **Red-step check:** SQLite `mode=rw` open coexists with held folder handles (same share flags as `_file`); if not, hold folders only and re-derive handles.
- **Command:** `<form> tests/storage/test_scope.py tests/storage/test_publish.py tests/storage/test_publish_rank.py tests/storage/test_private_storage.py tests/storage/test_namespace.py tests/storage/test_commit.py tests/storage/test_generation.py`
- **Rollback:** revert; no data change.
- **Dropped:** SCOPE-POSIX (held-fd chain) — no measurable gain on Windows, the only supported host (DESIGN §1).

### DOCTOR — lane L5: `kb doctor` names damaged projections

- **Owned:** `src/cognia/application/evidence.py` (`_health`, `_doctor` 530-549, `_capabilities` 484-486), `src/cognia/storage/publish.py` (`damaged_pinned`), `tests/application/test_doctor_projections.py` (new).
- **Depends on:** `evidence.py` (L2). **Parallel with:** L4 (it only adds a function to `publish.py`). **Risk:** R=2 (S5 naming).
- **Red tests (E, `kb`):**
  - `test_doctor_reports_hidden_bitrot`: byte flip + `os.utime` back on an off-page carried lexical file → `sqlite_integrity` FAIL + `projection:<key>`. **Today fails:** no `sqlite_integrity` in `checks`.
  - `test_doctor_reports_damaged_wiki` (F4): **today fails:** same.
  - `test_doctor_hidden_source_not_named`: damaged denied source → PASS, no entry. **Today fails:** `sqlite_integrity` absent.
  - `test_doctor_cap_256` (U, 300 keys): 253 + `projection:more`, `validate_result` passes. **Today fails:** `AttributeError: damaged_pinned`.
- **Controls:** capabilities unchanged (`test_evidence_read.py`); `test_evidence_config.py` (no store → `NOT_RUN`); `test_evidence.py:500`.
- **Red-step check:** the doctor context carries scope ids and epoch (`_context`, `evidence.py:181-183`).
- **Command:** `<form> tests/application/test_doctor_projections.py tests/application/test_evidence.py tests/application/test_evidence_read.py tests/application/test_evidence_config.py`
- **Rollback:** revert; no data.

### STAMP — lane L6: stat check and page confirmation

- **Owned:** `src/cognia/storage/publish.py` (stat check, `select=`, confirmation, `_reopened` 873-879), `src/cognia/application/evidence.py` (`_search_hits` passes `select`), `tests/storage/test_stamp.py` (new).
- **Depends on:** `publish.py`, `evidence.py` (L5); `lexical_stat` (L3). **Risk:** R=2 (S1).
- **Red tests:**
  - `test_search_hashes_no_unserved_file[3|30]`: `_file` 0, `file_digest` 2. **Today fails:** 9 / 90.
  - `test_search_handles[3|30]` (nt): 27 / 81. **Today fails:** 32 / 167 (after L4).
- **Controls:** `test_page_source_bitflip_dropped` (F2), `test_lookup_pinned_confirms_all`, `test_old_manifest_without_stat_still_served`, `test_malformed_lexical_marked_missing`; `test_generation.py:168-172`; `test_publish.py:925, 1250-1292`; `test_evidence.py:718-754`; `test_r_search_silent_empty.py`.
- **Command:** `<form> tests/storage/test_stamp.py tests/storage/test_scope.py tests/storage/test_publish.py tests/storage/test_generation.py tests/application/test_evidence.py tests/application/test_ingest.py tests/application/test_r_search_silent_empty.py`
- **Rollback:** revert; `lexical_stat` stays harmless.

### INDEX — lane L7: catalogue routes rank=None and exact search (gated)

- **Lead note 2026-12-23 (gate met):** measured on 46043d2 with small files: search 0.33 s at 100 sources, 2.34 s at 500, 3.19 s at 1,000 (about 3 ms per source: 1 SQLite connection, 5 statements, private-path and stat checks). The line numbers and counts below are older than STAMP, ORIGIN and REMOVE: take the current counts from the code and the present tests, and keep these results, not these numbers. A removed source (the `removed` map in the publication) must never be served from the catalogue, and an added-again source must be found again; test both.
- **Owned:** `src/cognia/storage/catalogue.py` (new), `src/cognia/storage/publish.py` (write in `_publish`, backfill in `_carry`, routing in `search_pinned`, `catalogue:<key>` in `damaged_pinned`), `tests/storage/test_catalogue.py` (new), `tests/application/test_catalogue_visibility.py` (new).
- **Depends on:** gate; `publish.py`, `generation.py` (1237 REMOVE). **Risk:** R=2 (visibility, integrity).
- **Red tests** (today all fail with `ModuleNotFoundError: cognia.storage.catalogue` unless noted):
  - `test_search_opens_constant[3|30]`: lexical opens 2 / 2, ACL 17 / 17, unrouted `os.lstat` 0. **Today fails:** 3 / 30, 54 / 378 (18 / 72 after L4).
  - `test_search_handles[3|30]` (nt): 26 / 26. **Today fails:** 27 / 81 (after L6).
  - `test_index_order_equals_per_source[fts|exact]` (R11a).
  - `test_catalogue_backfill_at_carry` (R14a): first ingest writes rows for uncatalogued carried members; second ingest hashes 0.
  - `test_catalogue_member_deleted_still_served` (R14b).
  - `test_catalogue_tamper_doctor` (R14c, E): `catalogue:<key>`.
- **Controls:** `test_hidden_source_identical_output[fts|exact]` (R11b), `test_index_missing_falls_back` (F16), `test_legacy_member_uses_per_source_path`; `test_publish.py:761`; `test_evidence.py:718-754`; `test_doctor_projections.py`.
- **Red-step check:** `namespace.py` placement checks accept an extra file in `projections/`; if not, the catalogue sits beside `publication.sqlite`.
- **Command:** `<form> tests/storage/test_catalogue.py tests/application/test_catalogue_visibility.py tests/storage/test_stamp.py tests/storage/test_publish.py tests/application/test_evidence.py tests/application/test_doctor_projections.py`
- **Rollback:** revert; old code ignores the catalogue file.

### RANKIDX — lane L8: ranked path on the catalogue (gated)

- **Lead note 2026-12-23:** `kb search` and `POST /v1/search` in lexical mode use this ranked path (`evidence.py`, `rank=Ranking(...)`), so the owner sees the gain only after this lane. Acceptance: the lead times 1,000 sources again; target below 1 s.
- **Owned:** `src/cognia/storage/publish.py` (`_search_ranked`, `_partial_tier` routing), `src/cognia/storage/catalogue.py` (part routing), `tests/storage/test_catalogue_ranked.py` (new).
- **Depends on:** `publish.py`, `catalogue.py` (L7). **Risk:** R=2.
- **Red tests:** `test_index_ranked_equals_per_source` (R11a ranked), `test_index_part_counts_equal_sum` (`n` = Σ rows). **Today fails:** `ModuleNotFoundError` (after L7: opens S, not M+U, on the ranked path — `test_search_opens_constant[ranked]` 3 / 30 vs 2 / 2).
- **Controls:** `test_publish_rank.py`; `test_hidden_source_identical_output[ranked]`.
- **Command:** `<form> tests/storage/test_catalogue_ranked.py tests/storage/test_catalogue.py tests/storage/test_publish_rank.py`
- **Rollback:** revert to L7 (ranked path per source).

### LEDGER — lane L9: membership rows (gated, reversible)

- **Owned:** `src/cognia/storage/migrations.py`, `src/cognia/storage/generation.py`, `src/cognia/storage/publish.py` (member-row writes inside `_swap` 810-843, on the `_fenced_writer` 794-808 connection), `tests/storage/test_ledger.py` (new).
- **Depends on:** gate; 1237 REMOVE; L8 if run. **Risk:** R=2 (core state).
- **Red test:** `test_snapshot_is_one_range_query`. **Today fails:** `no such table: evidence_member`.
- **Controls:** `test_generation.py`, `test_publish.py` (rows still carry `carried`).
- **Command:** `<form> tests/storage/test_ledger.py tests/storage/test_generation.py tests/storage/test_publish.py`
- **Rollback:** revert; the extra table is ignored.

### LEDGERREAD — lane L10: read the ledger, stop writing `carried` (one-way)

- **Owned:** `src/cognia/storage/publish.py` (`_pinned` 856-871, `_swap` 810-843), `src/cognia/storage/generation.py` (snapshot), `tests/storage/test_ledger_read.py` (new), `tests/application/test_evidence.py` (helper `legacy_source_ids` 815-830 only).
- **Depends on:** L9. **Risk:** R=2.
- **Red test:** `test_manifest_bytes_linear` (S=30 total < 2.5× S=15). **Today fails:** ≈ 4×.
- **Controls:** `test_old_carried_rows_still_read`; `test_evidence.py`.
- **Command:** `<form> tests/storage/test_ledger_read.py tests/storage/test_ledger.py tests/storage/test_generation.py tests/application/test_evidence.py`
- **Rollback:** one-way after the first publish without `carried` (D5).

## Owner decisions

| # | Decision | Recommendation |
|---|---|---|
| D1 | Carried MFX23: damage no longer blocks the next publish; served as missing (PARTIAL), named by `kb doctor`. `test_generation.py:238-249` rewritten. Staged MFX23 unchanged. | Accept |
| D2 | INDEX/RANKIDX/LEDGER are gated by the lead profile (< 3 s at 1,000 → wait). | Accept |
| D4 | Legacy and uncatalogued members are backfilled at the next ingest that carries them; until then searched per source in the same call. Doctor reports `catalogue:<key>` on any difference. | Accept |
| D5 | LEDGER after 1237 REMOVE; LEDGERREAD is one-way, own release. | Accept |
| D6 | L1–L6 go before 1237 CAPTRUTH/ORIGIN/REMOVE (table above). | Accept |
| D7 | Doctor uses existing `sqlite_integrity` + `dependency_status` detail codes; no schema change. | Accept |
| D8 | Under INDEX, damage in a source with no hit is reported by `kb doctor` only. | Accept |
