# Wave 1240 — DESIGN

Base and symbols: as in REQUIREMENTS (dev with 1238 ORDER merged; commit id not confirmed). Every count is **hand-derived (H)** from the cited lines and asserted by a named red test (PLAN); none was run. Times are estimates [A].

## 1. Steps, in lane order

Rule: remove repeated work first; change structure only behind the profile gate.

| Lane | Change |
|---|---|
| WINAPI | `storage/_win32.py` builds `WinDLL("kernel32")`, `WinDLL("advapi32")`, argtypes and the process SID once under a `threading.Lock` (SID cached only on success). `_ownership._windows_private` uses it; it still reads the ACL on every call. |
| VISBATCH | Batch visibility (§2). |
| SUPPRESS | `generation.suppressed_many` (§3). |
| SCOPE | Windows per-call `_Scope` (§4). |
| RENEW | Pin renewal per opened source on both search paths (§4.3). |
| CARRY | Metadata-only carry + `lexical_stat` (§5). |
| DOCTOR | `kb doctor` names damaged projections (§6). |
| STAMP | Stat check + page confirmation with `select=` (§7). |
| INDEX / RANKIDX | Gated catalogue that routes the query (§8). |
| LEDGER | Gated membership table (§9). |

Dropped: **SCOPE-POSIX.** The POSIX held-fd chain gives no measurable gain on Windows, the only supported host. Off `nt`, the scope holds no fds: `_qualified_path` under a scope keeps today's per-file `O_NOFOLLOW` re-walk (`_directory` 272-282), so link refusal (S2) is unchanged; only the per-call `_qualify` memo applies (R4 holds on every OS; handle counts are `nt`-only). Also dropped by lead decision 10: `rows_sha`, `PRAGMA quick_check`, POSIX `(st_dev, st_ino)` compare.

## 2. VISBATCH — one visibility call per phase

Today `_allowed` (`publish.py:539-540`) calls `visible(ctx, (ref,))` once per source in the loops (1021, 941) and once per hit, missing and legacy ref in the final phase (1041-1044, 989-992, 1003-1004): S+H calls (5 / 32). Each call in `evidence.py` `visible` (226-239) builds a new capture reader and runs `resolve_source` (233), i.e. one `_existing_database` (103-110) and one SELECT per ref (`capture.py:235-249`).

- `Publisher._visible_set(ctx, refs) -> set[tuple]`: epoch check, then **one** `self._visible(ctx, refs)`; the result is keyed by `(namespace, kind, id, revision)` (RefV1 is a dict). `search_pinned` and `_search_ranked` call it once over all manifest refs before the loop and once in the final phase over hit ∪ missing ∪ legacy ∪ (ranked: `eligible`) refs. Same subset semantics as `_allowed`: a ref is allowed iff it is returned.
- `_allowed` (539-540) stays for its other callers: the writers (638, 685, 716, 723, `_swap` 819), `legacy_sources` (1060, 1075) and `read_pinned` (1090, 1103). Only the search paths (941, 991, 1003-1004, 1021, 1042-1044) move to `_visible_set`. The search loops no longer call it, so `test_publish_rank.py:61-65` (which revokes S1 by patching `reader._allowed`) is rewritten in VISBATCH to patch `reader._visible` (the `visible_refs` attribute, 508) with the same S1-after-3rd-`_staged` rule; it is green on dev and after.
- `evidence.visible`: in-memory `_allowed` per ref (`evidence.py:220-223`, no I/O), then **one** `reader.resolve_sources(ctx, allowed)` for search/trace/read/context; it still fills `origins` (237).
- `SQLiteCaptureStore.resolve_sources(ctx, refs) -> dict[tuple, SourceVersion]`: `_check_namespace`, one `with self._connect()`, chunks of ≤ 400 refs: `… WHERE v.namespace = ? AND v.scope_ids = ? AND (v.source_id, v.revision) IN (VALUES (?,?),…)` = 2+2·400 = 802 parameters, below 999 (the oldest SQLite default). Non-`source_version` or foreign-namespace refs are left out, as `resolve_source` raises for them (236-237).
- Counts: visible calls 2 / 2; `_existing_database` per call R → 1; capture SELECTs ⌈R/400⌉. Publisher handles unchanged.

## 3. SUPPRESS — batched `suppressed`

`_HAS_SUPPRESSION` (`deny.py:116-128`) runs once per carried ref through `suppressed` (`generation.py:18`). `suppressed_many(conn, namespace, refs) -> set[tuple]` seeds the same recursive CTE with ≤ 200 refs per statement (800 parameters) and selects the seeds that reach a `deny_suppression` row. Statements ⌈(S−1)/200⌉ = 1 at S=3 and S=30. Property test against `suppressed` over a random lineage with denies at depth 0, 1, 2. `suppressed` stays.

## 4. SCOPE (Windows) and RENEW

### 4.1 Scope
`_Scope` lives for one public call (`search_pinned`, `legacy_sources`, `damaged_pinned`): the call sets a module `ContextVar` `_SCOPE` and resets it in `finally`, closing held handles. **No signature changes** (REQUIREMENTS must-not-change 4): `_root`, `_staged`, `_qualify_tree`, `_qualified_path`, `_connect`, `_verified_and_intact` read `_SCOPE.get()`; with no scope set (every other caller, every thread without one) nothing changes. Tests that patch `_root` with `lambda ctx:`, `_staged` with `lambda root, key:` or `_connect`/`_qualified_path` with `lambda *a, **kw:` keep working because no new argument is passed.
- **Lazy:** the scope opens nothing at entry. On the first qualified open under it, it opens and **holds** handles for anchor → root parts → `projections` (d+2) with `_windows_handle(directory=True)`. No FILE_SHARE_DELETE (`publish.py:237-238`), so no held folder can be renamed during the call. A call whose openers are all patched (`test_publish.py:1250-1292`) opens nothing.
- It memoises `_qualify` by path for this call only; a memo miss calls `publish._qualify` / `publish._private` through the module globals, so test patches still apply (S4: a patch flipped between two calls takes effect on the second).
- Under a scope, `_qualified_path` skips `_directory(path.parent)` when the parent is held and memo-hits `_qualify_tree`; sidecars and the file handle work as today.
- Per source: `_staged(root, key)` under a scope opens the gen folder (1 handle; the attribute check at 248-250 refuses a reparse point), holds it and qualifies it (memo). `_verified_and_intact` opens the 3 files under the held folder (1 handle each). `_connect(lexical)` takes 1 handle. Per-source opens still go through `self._staged`, so the call counter in `test_publish_rank.py:55-59` sees the same calls.
- `_windows_handle` uses `_win32.kernel32()` (WINAPI) instead of `WinDLL` at 242.
- Off `nt`: no held handles; the memo still applies and `_directory` re-walks per file (§1).

### 4.2 Counts after SCOPE (fixture d=6, w=3)
- ACL reads: (d+1) root+ancestors + 1 marker + w state files + 1 `projections` + 2 per opened source = 2S+12 → 18 / 72. A `_reopened` in `_partial_tier` (874-879) adds 0 (memo).
- Handles: chain d+2 + marker `_file` (d+2, `_root` 524) + state file 1 + 5 per opened source = 2d+5+5S → 32 / 167. Each `_reopened` adds 5 (STAMP: 2).

### 4.3 RENEW
`search_pinned` (loop 1019-1036), `_search_ranked` (loop 939-960) and `_partial_tier` (via a `renew()` callback) renew the pin after each opened source exactly as `legacy_sources` does (1066-1071): under `_visibility_guard`, check `self._pins.get(token) == pin` and expiry, then `replace(pin, expires=now + _PIN_TTL)`. Where `legacy_sources` raises `TimeoutError`, search returns `PinnedLookup((), (), True)` (stale), as its final phase already does (1038-1039). The final phase (1037-1039, 984-986) is unchanged. No new mechanism; no deadline is added (REQUIREMENTS, Deadline).

## 5. CARRY — metadata-only carry

`_carry` (771-792) keeps snapshot (777), superseded (782-783), `_digest`/namespace (786), and drops `_staged` (788) + `_verified_and_intact` (789). In their place: the metadata part of `_verified_and_intact` (455-459: raise "rebuild required" when `lexical_hash` is absent or ≠ `verified_lexical_hash`; `reason="carry"` when the `files` keys ≠ `_VIEWS`), with no I/O. `suppressed_many` is called once before the loop instead of `suppressed` at 784. `_manifest` (439-450) adds `lexical_stat = [st_size, st_mtime_ns]` of the new lexical file (one `os.stat` after `_hash_file`, 444). Old code ignores the key.

## 6. DOCTOR

Path: `cli/evidence.py:25` → `_dispatch` → `LocalEvidence._doctor` (`evidence.py:530-549`) → `validate_result`. Today's `_doctor` body becomes `_health()`; `_capabilities` (484-486) calls `_health()`, so its output is unchanged and it never sweeps.
- `_doctor` = `_health()` + `{"check": "sqlite_integrity", "required": False, "state": s}` (an existing enum value). `s` = `NOT_RUN` when `_context` fails or there is no publication; `PASS` / `FAIL` otherwise.
- Per damaged visible key: `dependency_status` gets `{"name":"evidence-projections","required":False,"state":"FAILED","detail_code":"projection:<key>"}`; ≤ 253 entries plus `"projection:more"` (schema `maxItems` 256 with the 2 existing).
- `Publisher.damaged_pinned(ctx, token) -> tuple[str, ...]` (detail codes): batch visibility, scope, renewal; for each visible member, full sha256 of lexical, wiki and dense against the manifest (the check `read_pinned` would do for wiki/dense; it has no production caller). Hidden keys are never opened or named.
- **Visibility action:** `_ROUTE_REFS["doctor"]` is `(None,)` (`evidence_config.py:25`; `authorize` checks the ref kind against it at 50), so a `_publisher("doctor")` would hide every source. `_doctor` builds its publisher with action `"search"` (the same visibility as the search that would serve the file). Red-step check: confirm on the `kb` harness that the doctor context carries scope ids and epoch (`_context`, 181-183).

## 7. STAMP — stat check and page confirmation

- `search_pinned(ctx, token, query, *, rank=None, select=None)`.
- Per visible source, before any open: the metadata check (455-459), so `test_generation.py:168-172` and `test_publish.py:1250-1292` stay green.
- **Stat:** the scope's held lexical handle (also used by `_connect`) gives `fstat`: regular, `nlink == 1`, `[st_size, st_mtime_ns] == lexical_stat`. Mismatch or no `lexical_stat` → full sha256 vs `lexical_hash`; failure → missing. The same check replaces the hash in `_reopened` (876-877). Handles per source: gen + lexical = 2.
- **Confirmation (fail closed by default):** after the scan, hash the lexical file of the selected keys. `select=None` = every key with hits (`lookup_pinned`, direct callers); `select=f` = keys of `f(hits)`; `_search_hits` passes its own selection (exact sort 366-368, `matches[:limit]` 369; ranked: first `limit` in order). A failing key loses its hits and joins `missing`; selection repeats until stable; each key is hashed once, so hashes ≤ min(M, K+f). Handles per confirmed key 2; ACL reads 0 (memo).
- wiki/dense are not hashed by search (F4 → doctor).

## 8. INDEX (gated) — a catalogue that routes the query

**Why no shared bm25:** FTS5 `bm25()` uses table-wide statistics (row count, average column size, per-term row counts), which in a shared table include other and hidden sources. So the per-source `lookup` (`lexical.py:263-291`) stays the only ranker; the catalogue only chooses which files to open.

**File** `projections/lexical-catalogue.sqlite` (rollback journal):
- `catalogue_units(row_id INTEGER PRIMARY KEY, gen, unit_id, anchor)`, index `(gen, unit_id)`;
- FTS5 `catalogue_fts` with the columns and options of `lexical_fts` (`lexical.py:206`), so a `_compile` MATCH selects the same rows;
- `catalogue_member(gen PRIMARY KEY, lexical_hash, rows, legacy INTEGER)`.

**Write.** In `_publish` after `_manifest` (758) and before `_swap` (768), the verified new source's rows are copied (delete then insert per gen; own `BEGIN IMMEDIATE`). **Backfill (R14a):** `_carry` reads `catalogue_member` once (⌈S/400⌉ statements); each carried member without a row matching its `lexical_hash` is hashed once and copied (legacy lexical files get `legacy=1`, no units). Bound: U_c opens + hashes on the first INDEX-era ingest, 0 after; it is the only carried-file read left and is excluded from R1 only while U_c > 0.

**Search, rank=None / exact / `lookup_pinned` (INDEX core):**
1. `_pinned` in the scope; one batch visibility call (§2); metadata check.
2. One catalogue stat + open (1 ACL read, 1 handle, 1 connection). Missing or unopenable → STAMP path for this call (F16).
3. ⌈V/400⌉ `SELECT gen, lexical_hash, rows, legacy FROM catalogue_member WHERE gen IN (…)`. Gens whose row matches the manifest `lexical_hash` and is not legacy are *catalogued*; the rest are **U** and go through the per-source STAMP path in the same call (not dropped).
4. ⌈C/400⌉ routing statements over catalogued gens: `SELECT DISTINCT u.gen … WHERE catalogue_fts MATCH ? AND u.gen IN (…) UNION SELECT gen FROM catalogue_units WHERE unit_id = ? AND gen IN (…)` (2·400+2 parameters). No bm25.
5. The routed M gens are opened through the scope with the STAMP stat check and searched by the unchanged `lookup`; confirmation as STAMP. Exact mode routes on the literal only; `_search_hits`' order key is unchanged.
6. `searched` = catalogued visible members with intact metadata + opened U members that passed (equal to the per-source count on an intact store). Unrouted members are not `lstat`ed, opened, ACL-read or hashed.
- Counts: opens M+U; ACL (d+3)+w+1+2(M+U) = 13+2M; handles 2d+6+2(M+U)+2·confirmed = 26; hashes ≤ min(M, K) (`lookup_pinned`: M).

**RANKIDX (ranked path on the catalogue):** routing adds gens matching the full expression or any plan part. `n` = Σ `catalogue_member.rows` over eligible catalogued visible gens (this equals `part_counts`' `total`, the unit count of the gen, `lexical.py:316-329`) + `part_counts` of U members; `dfs` and the partial tier run on routed gens only (a gen with no part match adds 0 to every df). So `weights(n, dfs)` and the tiers equal ORDER's.

**Doctor diff (R14c):** `damaged_pinned` adds `catalogue:<key>` when the visible member's `catalogue_member` row is absent, its `lexical_hash` ≠ manifest, or `rows` ≠ `count(*)` of its `catalogue_units` or of the file's units. A gen in the catalogue but in no visible manifest is never read (crash-orphan rows are invisible; the next publish of that key deletes them).

**Leak proof (R11b):** hidden gens are excluded inside each statement, no global statistic is read, and hidden files are never opened.

**Extra disk.** `catalogue_fts` holds the unit text a second time: about the size of the lexical files again (measured with the 10,000-file run before INDEX starts; more than 2x the lexical files stops the lane).

## 9. LEDGER (gated)

`evidence_member(namespace, member_key, artifact JSON, first_event, last_event NULL)` via `storage/migrations.py` `MIGRATIONS`; each publish writes O(1) rows in the `_fenced_writer` transaction (794-808); `snapshot`/`_pinned` read one range query; rows with a `carried` dict are still read. LEDGER writes rows (reversible); LEDGERREAD reads them and stops writing `carried` (one-way, D5).

## 10. Counted comparison at S=3 / S=30 (fixture: d=6, w=3, M=H=2, one-word query)

**Ingest, one `_carry`** (`_staged` 543-564 = 4d+8 handles + 2 ACL; `_verified_and_intact` 3 × `_file` = 3(d+4) handles):

| | today | after CARRY | test |
|---|---|---|---|
| handles (incl. state constant d+2) | (d+2)+(S−1)(7d+20) → 132 / 1806 | d+2 → 8 / 8 | `test_carry_handles_constant[S]` |
| ACL reads under `root/projections` | 2(S−1) → 4 / 58 | 0 / 0 | `test_carry_opens_no_carried_file[S]` |
| ACL reads, state DB (constant, not in R1) | d+1+w → 8–10 | same | — |
| `_file` / `file_digest` | 3(S−1) → 6 / 87 | 0 / 0 | same |
| SQL (`suppressed`) | S−1 → 2 / 29 | 1 / 1 | `test_carry_sql_statements_equal[S]` |

**Search, one `search_pinned`, rank=None** (ranked with a one-word query is identical; each `_reopened` repeats the per-source row):

| | today | SCOPE | STAMP | INDEX | test |
|---|---|---|---|---|---|
| handles | 2d+4+S(8d+24) → 232 / 2176 | 2d+5+5S → 32 / 167 | 2d+5+2S+2c → 27 / 81 | 2d+6+2(M+U)+2c → 26 / 26 | `test_search_handles[S]` (nt) per lane |
| ACL reads | 2d+6+S(d+6) → 54 / 378 | 2S+12 → 18 / 72 | 18 / 72 | 13+2M → 17 / 17 | `test_search_qualifies_shared_folders_once[S]`, `test_search_opens_constant[S]` |
| `file_digest` | 3S → 9 / 90 | 9 / 90 | c ≤ min(M,K+f) → 2 / 2 | 2 / 2 | `test_search_hashes_no_unserved_file[S]` |
| lexical opens | S → 3 / 30 | 3 / 30 | 3 / 30 | M+U → 2 / 2 | `test_search_opens_constant[S]` |
| `visible` calls | S+H → 5 / 32 (VISBATCH → 2 / 2) | 2 | 2 | 2 | `test_search_visibility_calls_bounded[S]` |
| `lstat` of unrouted members | 0 | 0 | 0 | 0 | `test_search_opens_constant[S]` |

c = confirmed keys. Today's per-source handles: `_staged` 4d+8 + 3 `_file` 3d+12 + `_connect` d+4 (`_directory(gen)` d+3 + 1, 339/358) = 8d+24; constant: marker `_file` d+2 (524) + state `_connect` d+2 (861). Today's ACL per source: `_staged` 2 + `_qualify_tree(gen)` d+3 (328-329, through the anchor) + file 1 = d+6; constant: `_qualify_tree(root)` d+1 + marker 1 (521-523) + `_qualify_tree(root)` d+1 + w (861). Red tests assert the S=30 − S=3 slope and the S=3 value; where w may vary, only the slope.

The tables count the Lab fixture, whose `visible_refs` is in memory. Through `kb`, each `evidence.visible` ref also opens `capture.sqlite` with `_connect` (`evidence.py:106, 233`), which adds its own root walk (d+2 handles, d+1+w' ACL reads by the state-DB formula). Today that is one open per ref per call = S+H opens per search (5 / 32); after VISBATCH 2. Under a scope (SCOPE) the root walk of these opens is a memo hit, because `capture.sqlite` sits under the held root; paths outside the held chain take today's path.

| other | today | after |
|---|---|---|
| `_existing_database` per `visible` over R refs | R → 3 / 30 | 1 (VISBATCH) |
| `capture.sqlite` opens per `kb search` | S+H → 5 / 32 | 2 (VISBATCH) |
| `ctypes.WinDLL` per `_windows_handle` / `_windows_private` | 1 / 2 | 0 after warm-up (SCOPE / WINAPI) |

## 11. Fault table

| # | Fault | Today | After | Test |
|---|---|---|---|---|
| F1 | Carried lexical file appended/truncated/rewritten, source has hits | carry hash blocks publish; search hash | stat → hash → missing (PARTIAL; strict → INCOMPLETE_COVERAGE) | `test_evidence.py:718-735`; D1 rewrite of `test_generation.py:238-249` |
| F1' | Same, source with **no** hits | search hash → missing | STAMP: stat → missing. INDEX: not routed, not reported by search; doctor names it (D8) | `test_doctor_reports_hidden_bitrot` |
| F2 | Byte flip, size+mtime restored, on page | hash | confirmation drops hits | `test_page_source_bitflip_dropped` |
| F3 | Same, off page | hash | doctor `projection:<key>`; structural damage → `DatabaseError` → missing | `test_doctor_reports_hidden_bitrot`, `test_malformed_lexical_marked_missing` |
| F4 | wiki/dense damaged | search hash (`read_pinned` has no production caller) | doctor only | `test_doctor_reports_damaged_wiki` |
| F5 | Older valid copy restored | hash | stat differs → hash → missing | F1 tests |
| F6 | Reparse point at gen/file | `_staged`/`_file` | scope child open, attribute check | `test_scope_refuses_reparse_child` |
| F7 | Ancestor swapped mid-scan | re-walk per file | held handles block the rename | `test_scope_holds_ancestors` |
| F8 | Unsafe ACL on root/ancestors | per file | once per call | `test_private_storage.py:386-392`, `test_scope_memo_is_per_call` |
| F10–F12 | Hidden / revoked mid-scan / epoch change | `_allowed` per ref | batch call per phase | `test_hidden_source_never_opened`, `test_revoked_during_scan_dropped`, `test_epoch_change_mid_scan_hides_all` |
| F13 | Unverified legacy artifact | 455-456 | same check, no I/O | `test_generation.py:138-191` |
| F15 | Catalogue rows altered/dropped (same user) | — | member row missing → U (still searched); units dropped → doctor `catalogue:<key>` | `test_catalogue_member_deleted_still_served`, `test_catalogue_tamper_doctor` |
| F16 | Catalogue missing | — | STAMP path for the call | `test_index_missing_falls_back` |
| F17 | Coarse mtime + same-size rewrite | hash | F3 class; doctor | D1 test asserts the stat differs first |

## 12. Crash and concurrency

- CARRY adds no state. `lexical_stat` is written with the manifest INSERT at `_swap` (833), atomically with the pointer.
- The scope holds handles for one call; a concurrent rename fails for that moment, as `_directory` already makes it fail per file today.
- Catalogue rows commit before `_swap`; a crash between leaves rows of a gen in no manifest → never routed.
- LEDGER rows commit in the `_fenced_writer` transaction.

## 13. Rejected

Verified-at cache file; background verifier; mtime-only compare; one merged DB replacing per-source files (changes bm25, needs a reindex); bm25 or window functions over a shared table; cross-call handle cache (blocks repair); end-only visibility filter (breaks S3); thread pool (lowers the constant only); stat-only carry check (O(S) opens per ingest; D1 fallback only); POSIX scope (§1).
