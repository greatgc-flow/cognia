# Wave 1240 — Ingest and search that stay fast at a thousand files: REQUIREMENTS

Base: the cognia `dev` checkout read on 2026-12-23, **with wave 1238 ORDER merged** (`publish.py:927` `_search_ranked`, 873 `_reopened`, 881 `_partial_tier`; the ORDER worktree no longer exists). The commit id is not confirmed (`git -C` denied). Every line number in this package is from that checkout. Merged: RHAND (1234), 1238 RANK (`lexical.py:120, 300, 316, 331, 338`) and 1238 ORDER. Not merged: 1237, 1239.

Symbols (DESIGN §10 derives every count):
- **S** = sources in the pinned generation (current + carried); **V** = visible sources; **M** = visible sources with a hit; **H** = hit rows; **K** = top_k (≤ 100);
- **d** = path parts of the store root below the drive; **w** = `publication.sqlite` + its present sidecars (1–3);
- **U** = visible members without a matching catalogue row (INDEX); **f** = page keys that fail confirmation.
- "handles" = calls of `publish._windows_handle` (Windows; one `CreateFile` each). "ACL reads" = calls of `publish._private`.

Test levels: **U** unit; **C** component (real `Publisher`, `Lab` fixture `tests/storage/test_publish.py:48-112`); **E** end to end through the `kb` harness (`tests/application/test_evidence.py` `config`/`kb`; output passes `cks.validate_result`). The fixture for every count: Lab store, d = 6, w = 3, one-word query with hits in 2 sources (M = H = 2), so ORDER's partial tier does not run. Numbers are hand-derived; red tests assert them; nothing was run.

## Functional requirements

| ID | Requirement | Acceptance rule (testable) | Lane | Level |
|---|---|---|---|---|
| R1 | Carrying a source does not read its files. | During `_carry` at S=3 and S=30: `_file` = 0, `file_digest` = 0, ACL reads on paths at or below `root/projections` = 0, handles = **d+2 = 8** at both S. Today 6/87, 6/87, 2(S−1) = 4/58, (d+2)+(S−1)(7d+20) = 132/1806. The state-DB connection (`publish.py:776`) is a stated constant and is **not** counted in the ACL rule: d+2 handles and d+1+w ACL reads (8–10). After INDEX the rule holds when U = 0 (R14 bounds the one-time backfill). | CARRY | C |
| R2 | Ingest SQL does not grow with S. | SQL statements during `_carry` are equal at S=3 and S=30 (today S−1 `suppressed` calls, `publish.py:784`). `suppressed_many` returns exactly `{r : suppressed(r)}`. | SUPPRESS, CARRY | U + C |
| R3 | Carry still refuses an unverified legacy artifact before the CAS. | `tests/storage/test_generation.py:138-191` stay green unchanged. | CARRY | C |
| R4 | A search qualifies each shared folder once and holds the folder chain once. | rank=None and ranked: ACL reads = (d+3)+w+2·(sources opened) = **2S+12 → 18 / 72** (today S(d+6)+2d+6 = 54 / 378); root, each ancestor, marker, state files and `projections` 1 each; a reopen by `_partial_tier` adds 0. Handles = 2d+5+5S = **32 / 167** (today 2d+4+S(8d+24) = 232 / 2176). | SCOPE | C (nt for handles) |
| R5 | One visibility decision per phase. | Lab `visible` calls per `search_pinned` = **2** at S=3 and S=30, on both paths (today S+H = 5 / 32). | VISBATCH | C |
| R6 | One `visible` call opens `capture.sqlite` once. | `evidence._existing_database` calls per `visible` over R = 3 and 30 refs: **1** (today R); capture SELECTs ⌈R/400⌉. | VISBATCH | U |
| R7 | Search does not hash a file it does not serve. | `_file` = 0; `file_digest` = keys confirmed ≤ min(M, K+f) → **2 / 2** (today 3S = 9 / 90). `lookup_pinned` and a direct `search_pinned` without `select` confirm every key with hits (M). Handles = 2d+5+2S+2·confirmed = **27 / 81**. | STAMP | C |
| R8 | ctypes set-up once per process. | After a warm-up, 100 calls of `_ownership._private` and of `publish._windows_handle` add **0** `ctypes.WinDLL` (today 2 and 1 per call). | WINAPI, SCOPE | U (nt) |
| R9 | A long scan does not go stale by its own length. | Fake clock +1 s per opened source, 90 sources: `search_pinned` returns `stale=False` with all hits, on both paths. | RENEW | C |
| R10 | Search cost independent of S (INDEX, gated). | rank=None / exact / `lookup_pinned`: lexical opens = M+U = **2 / 2**; hashes ≤ min(M, K) (`lookup_pinned`: M); ACL reads = (d+3)+w+1+2(M+U) = **13+2M = 17 / 17**; handles = 2d+6+2(M+U)+2·confirmed = **26 / 26**. S-dependent work is only: 1 catalogue stat, ⌈V/400⌉ `catalogue_member` reads, ⌈V/400⌉ routing statements, ⌈S/400⌉ capture SELECTs and O(S) in-memory `authorize`. `os.lstat`, open, ACL read and hash of an unrouted member: **0**. | INDEX | C |
| R11 | INDEX output equals the per-source path and leaks nothing. | (a) On an intact store, with and without the catalogue: hits, rank, order, warnings, coverage, `searched`, truncation **equal** in `fts`, `exact` (INDEX) and ranked (RANKIDX). (b) Store A (hidden source captured and denied) vs B (never captured): identical output; no log record names the hidden ref. | INDEX, RANKIDX | C + E |
| R12 | The manifest stops growing as S². | At S=30 the total `length(manifest)` < 2.5× the total at S=15 (today ≈ 4×). | LEDGER | C |
| R13 | `kb doctor` finds damage search no longer checks. | Byte flip + `os.utime` back on an off-page carried file → `checks` has `{"check":"sqlite_integrity","required":false,"state":"FAIL"}` and `dependency_status` has `detail_code == "projection:<key>"`; passes `validate_result("doctor")`; a hidden damaged source is never named; `capabilities` unchanged. | DOCTOR | E |
| R14 | No member is dropped by the catalogue. | (a) The first ingest under INDEX that carries an uncatalogued member writes its `catalogue_member` row (after it U = 0; legacy lexical files get a row flagged legacy and stay on the per-source path). (b) Search with a member's `catalogue_member` row deleted still returns its hits (it is in U, searched per source). (c) `kb doctor` reports `catalogue:<key>` when `catalogue_member` is absent, its `lexical_hash` differs from the manifest, or its `rows` differs from the unit rows in the catalogue or in the file. | INDEX | C + E |

**Deadline (stated, nothing added):** the request deadline is checked only at admission (`application/guard.py:84-97`). Inside cognia, `deadline_at` is read only by `_capture` (`evidence.py:259`); search has no deadline check, and none is added. `read_pinned` (`publish.py:1081`) has **no production caller** (Grep over `src/`), so damaged carried wiki/dense (F4) is caught only by `kb doctor` once DOCTOR lands.

## Safety requirements (hold after every lane)

| ID | Protection | Acceptance rule | Level |
|---|---|---|---|
| S1 | A damaged or replaced file is never served. | `test_evidence.py:718-735` green unchanged; byte flip with mtime restored in a page source → dropped and missing. | C + E |
| S2 | Links and reparse points are refused. | `test_private_storage.py`, `test_namespace.py` green; Windows: a junction swapped in for `projections/<key>` during a scan → that source missing, never read. | C |
| S3 | A source the caller may not see is never opened. | No file of a denied source is opened (INDEX: not even `lstat`ed). | C |
| S4 | A folder with unsafe rights is refused. | `test_private_storage.py:386-392` green; a `publish._private` patch flipped between two calls takes effect on the second call. | C |
| S5 | A hidden source is never named. | `test_evidence.py:747-754` green; R11(b); R13 hidden case. | E |

## Non-functional targets (lead measurements; times are estimates [A])

| Target | Measure | Reached by |
|---|---|---|
| Ingest at 1,000 files ≤ 1.5× ingest at 20 | `_pkg/tools/bench/kb_scale.py 1000 100` | SUPPRESS + CARRY [A ≈ 1.0–1.2×] |
| Search at 1,000 files ≤ 3 s | same run | WINAPI + VISBATCH + SCOPE + RENEW + STAMP [A ≈ 1.5–2.5 s] |
| Search at 10,000 files: 2S + 21 = 20,021 handles after STAMP, 26 after INDEX; ingest 8 handles at every size | `kb_scale.py 10000 1000 profile`, once after STAMP | lead |
| **Gate for INDEX, RANKIDX, LEDGER** | Built when search takes ≥ 3 s at 1,000 files or ≥ 10 s at 10,000 files after STAMP; otherwise they wait for an owner need (PLAN, Gate). | lead |

## Must not change

1. Published stores work without a reindex: a manifest without `lexical_stat` falls back to a full hash; uncatalogued and legacy members use the per-source path in the same call.
2. Output contracts: CKS schemas unchanged; `kb search/trace/read/context` output identical, including the exact-mode key `(unit_id != query, rank, key, unit_id)` (`evidence.py:366-368`); `kb doctor` only adds values the schema allows; `capabilities` unchanged.
3. `Publisher` constructor, the `visible_refs` contract, `PinnedLookup` fields, `lookup_pinned(ctx, token, unit)`; `search_pinned(ctx, token, query, *, rank=None)` gains only keyword-only `select=None` (None = confirm every key with hits).
4. Signatures of `_directory`, `_qualify_tree`, `_qualify`, `_file`, `_managed_exists`, `_connect`, `_qualified_path`, `Publisher._root`, `Publisher._staged`, `_verified_and_intact` are **unchanged** (used by `storage/namespace.py`, `evidence.py:106, 283-284`, and patched by tests as `lambda ctx:` at `test_publish.py:1244, 1277`, `test_commit.py:648`, `lambda root, key:` at `test_publish.py:1261`, `test_publish_rank.py:55`). The search scope is passed through a module `ContextVar` (DESIGN §4.1), not through parameters. Additive only: new `SQLiteCaptureStore.resolve_sources`, `generation.suppressed_many`, `Publisher.damaged_pinned`, `Publisher._visible_set`.
5. MFX23 for the **staged** generation (`_inventory`, `publish.py:755`) is unchanged; for carried placements it changes only by D1.
6. IMP-5 (`docs/DECISIONS.md:108`): an unverified legacy artifact needs a rebuild, in carry and in search.
7. No new dependency, background process, user setting, GPU or network.
8. Paths stay relative to one store root; the catalogue never spans two stores.
