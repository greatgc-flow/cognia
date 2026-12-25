# Search speed: analysis and proposed requirements (written 2026-12-25, after 19:36 KST)

Code read at `dev` `01ce4da` (read-only). No code was run. `P` = `src/cognia/storage/publish.py`, `E` = `src/cognia/application/evidence.py`, `L` = `src/cognia/retrieval/lexical.py`, `C` = `src/cognia/storage/catalogue.py`. READ = seen in code; INFERRED = reasoned, not measured.

## 0. Key findings
- The backlog premise is partly done. The catalogue already picks which files to open (`P:1599`, `C:85`), so a word in every file still opens every file.
- The catalogue already stores every input of the ranked order: unit id, anchor, body and grams (`C:16-23`). Ranked search uses no bm25 (`ranking.py:33-38`), so ranking from the catalogue can give identical output without a schema change.
- That alone may not reach the target. The rare-word search (about 20 of 1,000 files match) takes 0.72 s wall and grows 0.27 -> 0.72 s from 250 to 1,000 files (`MEASUREMENTS.md` 2.1). The per-source fixed cost has to drop too (INFERRED).
- Multi-word queries with fewer than `top_k` full hits reopen each eligible file twice more (`P:1530`, `P:1552`). `kb_scale.py` does not measure this.

## 1. Call chain (`kb --data-root X kb search --top-k 20 -- <word>`, default lexical mode)
1. `cli/main.py:230 main` -> `:249 evidence.run` -> `cli/evidence.py:544 _request`, `:550 open_evidence`, `:557 facade.dispatch`
2. `E:229 execute` -> `resolve_pin` `E:245` (`Publisher.current`, `P:957`) -> `facade.py:211 execute` -> handler `_search` `E:668`
3. `E:677 _search_hits` `E:721`: `Ranking(limit, origins)` `E:735`; `publisher.pin` `E:744` (`P:1342`, calls `current` again); `search_pinned` `E:745`
4. `P:1701 search_pinned` (`@_scoped`, `P:436`) -> `P:1575 _search_ranked`
5. `P:1421 _pinned` (state DB, `json.loads` of the generation manifest) -> `plan_query` `L:120` -> `_visible_set` `P:1589`/`P:902` -> `visible` `E:544` -> `capture.py:255 resolve_sources`
6. `_catalogued_hashes` `P:760` -> `catalogue.nonmatches` `P:1599`/`C:85`; stamp check of each nonmatch `P:1603-1607`
7. `_scan` `P:1440` over routed files -> `_search_index` `P:669` -> `_stamped_index` `P:698` -> `_connect` `P:563` -> `_qualified_path` `P:511`; `read` `P:1612` -> `literal_hit` `L:293`, `full_facts` `L:300` -> `_facts`/`unit_facts` `L:352`/`L:129`
8. Sort `P:1639-1640` (`ranking.full_key`) -> `_partial_tier` `P:1513` (only if slots are free and the query has 2+ parts) -> `_confirm` `P:1497`/`_hash_served` `P:729` (served files only) -> second `_visible_set` `P:1679`
9. Back in E: `_warn_missing_files` `E:689` (resolve again, lstat per hit source), `_with_origin` `E:942` (reads raw bytes of hit sources)

## 2. Per-query work (N = visible sources, M = routed files, R = matching lines)
Once per query (READ):
- State DB opened by `current` twice and `_pinned` once; `json.loads` of an N-entry manifest.
- `resolve_sources` over N refs twice (start and end), one `capture.sqlite` open each, plus per-ref `policy.authorize`; then again for hit sources (`E:695`, `E:958`).
- Catalogue: one open, member rows in chunks of 400, one FTS `MATCH` over the whole catalogue, one `unit_id` query per chunk.
- Page: hash of at most `top_k` lexical files; raw bytes of hit sources for line numbers.

Per nonmatching source (READ): `_managed_exists` + `os.lstat` (`P:1606`). No open.

Per routed source, so N for a common word (READ):
- `_staged` folder check; `_qualified_path`: **lstat of every ancestor folder on every connect** (`P:497-498`, not memoised), privacy check (ACL; memoised per call), 4 lstats for DB and sidecars, one handle.
- `sqlite3.connect`, 2 PRAGMAs, `pragma_table_info` (legacy), `literal_hit`, `full_facts`, close; stamp lstat; pin renew.

Per matching line (READ): row fetch of the body, NFC + lowercase + regex tokenisation, `json.loads(anchor)`, dataclass, `_typed`, anchor-source filter, one sort key.

Rare word: M is about N/50, so the cost is mostly the once-per-query and nonmatch work, linear in N. Common word: M = N, R about 10 per file in the synthetic corpus (profile: 10,267 `findall`).

Old profile (`_pkg/plan/results/scale-46043d2.txt`, commit `46043d2`, before the ranked catalogue; 4.09 s under cProfile, own time):

| Cost | s | Calls |
|---|---|---|
| `sqlite3.execute` | 0.92 | 5,027 |
| `_windows_private` (ACL) | 0.43 | 2,066 |
| `nt.stat` | 0.38 | 14,120 |
| `sqlite3.connect` | 0.20 | 1,006 |
| CreateFile + fetchall + close | 0.24 | - |

INFERRED: opening and qualifying files dominates; tokenising and JSON are under about 0.3 s. Part of the `execute` time is probably SQLite loading each file's schema (FTS5) on the first statement. The profile is not of the current code.

## 3. Ranking data per candidate
| Need | Per-source file (today) | Catalogue (`projections/lexical-catalogue.sqlite`) |
|---|---|---|
| unit id, anchor (`start_byte`, `source`) | `lexical_units.unit_id, anchor` | `catalogue_units.unit_id, anchor` |
| body (E and L, computed at query time) | `lexical_fts.body` | `catalogue_fts.body` (rowid = `row_id`) |
| full/part match | `lexical_fts` | `catalogue_fts`, same columns and options |
| units per source, part counts | `count(*)` queries | `catalogue_member.rows`; `GROUP BY gen` |
| literal id hit | `lexical_units` | `catalogue_units_gen (gen, unit_id)` |
| validity | manifest `lexical_hash`, `lexical_stat` | `catalogue_member.lexical_hash, rows, legacy` |

Not in the catalogue: units of legacy files (member row only), and any integrity proof of its own rows. Source order comes from `capture.sqlite` (origins, `E:558`), not from either. E and L are not stored anywhere.

## 4. Candidate changes (effects are INFERRED)
**C1. Rank from the catalogue (backlog direction).** For current, non-legacy members with a matching stamp, take literal hits, full facts and part counts/rows from the catalogue in one read transaction; keep `_scan` for all others and on any catalogue error.
- Files: `C` (A), `P` (A); small reuse hook for `_facts` in `L` (C). No contract change, no migration.
- Effect: removes N opens, about 2-2.5 s of CPU; common word approaches rare-word time plus 0.1-0.3 s for R rows, about 0.9-1.1 s. Not safely under 1 s alone. It also removes the two multi-word reopen passes.
- Integrity (lead decision): catalogue rows are unhashed, yet would set order and anchors. Today they can already hide a source (routing). Proposed rule: every served source file is hashed, and its served unit id and anchor are compared with the file row; a mismatch falls back to the file path. Also require row count = `member.rows` (`C:105` rule; `nonmatches` checks only the hash).
- Behaviour risk: a damaged but same-stamp unserved file is no longer reported `missing` or removed from partial weights (already so for nonmatches); per-source ACL/reparse checks no longer run for unserved sources; statistics must be identical.
- Oracle: `test_catalogue_ranked.py::test_index_ranked_equals_per_source` (equality stays; its opened-files assertion at line 56 must change), `..._last_part`, `..._reports_missing_nonmatch`, `..._scans_unusable_member`, `test_index_part_counts_equal_sum`; `test_catalogue.py` (`legacy_member`, `member_deleted_still_served`, `runtime_error_falls_back`, `busy_catalogue`); `test_stamp.py` (bitflip, hash only served, deleted/non-plain, revocation); `test_renew.py`; `test_publish_rank.py`; `application/test_catalogue_visibility.py`.

**C2. Cut the per-source fixed cost.** Candidates: parse the manifest and resolve visibility once where safe; one stat instead of `_managed_exists` + `lstat` at `P:1606`; reuse resolved versions in `E:689`/`E:942`.
- Files: `P` (A), `E` (D). No contract or format change.
- Effect: needed for margin under 1 s; size unknown until a rare-word profile exists.
- Risk: the second visibility check is the revocation guard and must stay. Oracle: `test_visibility_batch.py` (calls bounded, revoked, epoch), `test_scope.py`.

**C3. Cheaper per-file open (also speeds the fallback path).** Memoise ancestor lstats inside one `_Scope`; skip `synchronous`/`foreign_keys` PRAGMAs on reads; merge the legacy, literal and full queries.
- Files: `P` (A), maybe `L` (C). No format change.
- Effect: perhaps 0.5-1.0 s of 3-4 s; cannot reach 1 s alone.
- Risk: security checks (reparse and ACL) change; needs review against the threat model. Ranking risk low. Oracle: `test_scope.py` (memo is per call, reparse child, holds ancestors), `test_publish.py`, `test_lexical_rank.py::test_ranked_reads_execute_no_schema_statements`.

**C4. Precomputed rank facts in the catalogue (only if C1+C2 miss).** Store word count (and tokens) per unit; parse anchors lazily.
- Files: `C` (A), `L`/`ranking.py` (C). Derived-store schema change: needs a catalogue version and rebuild or a fallback for old catalogues (`CREATE IF NOT EXISTS` will not add columns; refill happens only at publication).
- Effect: perhaps 0.1-0.2 s at 1,000 files, more for long lines. Ranking risk: tokenisation drift; oracle `test_unit_facts_exact_vs_gram`, `test_full_facts_matches_compile`, `application/test_search_order.py`.

Not proposed: threads over files (`_Scope` is a `ContextVar`, pin renewal is sequential) or caches across calls (the CLI is one process per call).

## 5. Proposed requirements
Superseded (2026-12-25): the requirements in force are in `REQUIREMENTS.md`, and `PLAN.md` section 5 records how the target is read (SS-1: in-process CPU median of five or more samples, wall time reported beside it; no separate idle-PC run, owner decision). The list below is the proposal as first written.
1. SS-1: At 1,000 files x 60 lines (`kb_scale.py`, seed 7), common-word search median is under 1.0 s wall and CPU, on an idle PC, in process (interpreter start excluded; owner to confirm). Use at least 5 samples.
2. SS-2: A two-part and a three-part query that leave free slots (partial tier over many sources) also meet SS-1.
3. SS-3: Rare-word search does not get slower than the idle baseline (10% tolerance).
4. SS-4: `PinnedLookup` (hits, order, ranks, missing, legacy, searched, partial, stale) and the CLI result are identical with and without the catalogue on intact stores, incl. Korean, literal-id, partial, legacy and mixed-member cases.
5. SS-5: Every served hit comes from a source whose lexical file hash was verified in this call; hidden or revoked sources are never served and do not affect statistics.
6. SS-6: Absent, stale, incomplete, legacy, busy or damaged catalogue falls back to the file path with the same result; no publication is needed for correctness.
7. SS-7: No change in `src/cognia/contracts/` and no migration of published data. A catalogue schema change (C4 only) is versioned and rebuildable.
8. SS-8: Lexical-file opens for a common-word search on current members stay bounded by a constant (not N); assert with `_lexical_opens` (`test_catalogue.py:37`).
9. SS-9: Peak memory at 1,000 files grows by no more than an agreed bound over the baseline (propose 50 MB; baseline NOT_RUN). Catalogue rows are streamed, bodies not retained.
10. SS-10: Ingest CPU per file and disk size at 1,000 files do not grow by more than 10%.

## 6. Order and parallel work
Superseded (2026-12-25): the order in force is in `PLAN.md`; W0 was done as Step 0 on the kept corpus without an idle-PC baseline (`PLAN.md` section 5). The list below is the order as first proposed.
- W0 (first; lead tool `_pkg/tools/bench/kb_scale.py`): idle baseline of current `dev`; add rare-word and multi-word timing and profile; optionally keep or reuse the corpus (ingest takes about 29 min per run). Also required by row 44 ("measure on an idle PC first").
- W1: C1 (lane A, `P` + `C`; lane C hook in `L` first or in the same brief). W2: C2 in `E` (lane D) can run in a parallel worktree.
- C2's `P` part and C3 also edit `P`: one writer per file, so run them after W1 in the same lane A worktree or serially.
- C4 only after re-measuring W1+W2; it shares `C` and `L` with W1, so it is serial.
- Equality tests can be written in parallel only in a new test file; existing storage tests belong to the W1 writer.

## 7. Open questions and NOT_RUN
Questions:
1. May unserved sources be ranked and counted from unhashed catalogue rows (C1)? May their per-folder checks be skipped?
2. Is "below 1 s" wall or CPU, in process or full CLI start, and on which corpus size and line length?
3. Is hybrid mode in scope? It uses the same ranked search (`E:822`), plus model and vector time.

NOT_RUN / not verified:
- No tests, benchmark or CPU profile. No memory measurement. No idle-PC timing. No profile of the ranked code.
- Tests are cited mostly by name and docstring; only `test_catalogue_ranked.py` and part of `test_stamp.py` were read.
- Exact-ID mode, hybrid path, `facade.py`/dispatch internals and `_private` internals were not analysed.
- `a322330..HEAD` adds a stamp `lstat` per nonmatch and storage-fault handling in `P`, so published timings predate the current code.

Profile command for later (Git Bash, idle PC, about 30 min; prints own-time top 18 for one common-word search and one ingest; it cannot profile a rare word without a W0 change):
```
PYTHONPATH={{REPOSITORY}}/src {{REPOSITORY}}/.venv/Scripts/python.exe {{PACKAGE}}/tools/bench/kb_scale.py 1000 250 profile > {{PACKAGE}}/plan/results/scale-profile-ranked.txt
```
