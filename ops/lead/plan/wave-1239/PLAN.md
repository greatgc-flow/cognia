# Wave 1239 — Search by meaning (opt-in, CPU, offline) — PLAN

Base: cognia `dev` = `a584734276533e31df7814556c6e6b17c9b39389` (`.git/refs/heads/dev`, 2026-12-23; the `d673f5c` entry in `.git/packed-refs` is stale). Nothing in cognia was changed by this package. Requirements `F1…F20`, `N1…N6`: REQUIREMENTS. Design sections `§n`: DESIGN. Gaps `G1…G13`: ANALYSIS §4. The base already contains wave-1234 RHAND (`_search_hits`, `_pack`), REINDEX/MCPRO and wave-1238 RANK (`retrieval/lexical.py:113-138`, `:300-349`); still unmerged and waited for: 1234 RCLI, 1238 ORDER, 1237 CAPTRUTH/ORIGIN/REMOVE/STARTMSG (ANALYSIS §6). Merge order and the fallback when a predecessor slips: §2.

**Lead update after the score (93 PASS, 2026-12-23), wins over older text here, in ANALYSIS and in DESIGN:** `dev` = `2a3d045` contains 1238 ORDER. `origins` in `evidence.py` came with ORDER; 1237 CAPTRUTH, ORIGIN, REMOVE and STARTMSG are still not merged (`_ACCEPTED_UNSWAPPED` is older code). Line numbers of `evidence.py` and `publish.py` moved by 4 to 20 lines: find code by name. Order on these two files: wave-1240 lanes up to STAMP, then 1237, then L4 and L5b here. L1 starts first; L2 and L3 start right after L1 merges and import from it (no local stubs).

Conventions
- `<WT>` = the lane's worktree; `<PY>` = `D:/Engram2/workspace/cognia/.venv/Scripts/python.exe`.
- Focused command form (same as waves 1234/1237/1238): `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> <files>`. The full suite is run once by the lead at integration, not by lanes.
- Size: S ≤ 150 changed lines incl. tests, M ≤ 400, L ≤ 700.
- Reviewers: 2 for product code and for stored data, security or data loss; 1 for tests or documents only (`docs/WORKING-INSTRUCTIONS.md`). SEMCORE, SEMWIN and SEMCLI were planned with 1. SEMWIN and SEMCLI got their second review on 2026-12-23: SEMWIN approved after its merge, SEMCLI changed (fcb0150) before its merge.
- Test levels U/S/A/C/L as in REQUIREMENTS §2.

## 1. Lane table

| Lane | Title | Risk | Size | Can start | Depends on |
|---|---|---|---|---|---|
| SEMCORE — L1 | Pure functions: settings, fingerprint, text rule, floor, merge, fusion | R=2 | S | **now** | — |
| SEMSTORE — L2 | Sidecar file: atomic write, validation, batched read | R=2 | M | **now** | L1 to **merge** (`chunks`); starts on a local stub, see §2 |
| SEMMODEL — L3 | Embedder protocol, real opener, fake embedder, calibration set, live test | R=2 | M | **now** | L1 to **merge** (`SemanticSettings`, `fingerprint`); starts on a local stub, see §2 |
| SEMPUB — L4 | `Publisher` methods: targets, write, search over pinned sidecars | R=2 | M | after merges | L1, L2; 1238 ORDER (hard); 1237 CAPTRUTH, ORIGIN, REMOVE (merge order; §2 fallback) |
| SEMCFG — L5a | Config keys `semantic_profile`/`semantic_floor` → `.semantic` | R=2 | S | after 1237 STARTMSG | L1 (for `SemanticSettings`); 1237 STARTMSG |
| SEMSVC — L5b | `hybrid` search, capture hook, `embed`, doctor | R=2 | L | after merges | L1, L3, L4, L5a; 1238 ORDER (hard); 1237 CAPTRUTH, ORIGIN, REMOVE (merge order; §2 fallback) |
| SEMWIN — L5c | embed a line with its two neighbours | R=2 | S | after SEMSVC merges, before SEMCLI | L5b |
| SEMCLI — L6 | `kb search --mode meaning`, `kb embed` | R=2 | S | after merges | L5b; 1234 RCLI; 1237 STARTMSG, REMOVE |

Merge order on shared files (full rule and fallback in §2): `evidence.py` and `publish.py`: 1238 ORDER → 1237 L3 CAPTRUTH → 1237 L4 ORIGIN → 1237 L6 REMOVE → **L4** (`publish.py`) → **L5b** (`evidence.py`). `evidence_config.py`: 1237 STARTMSG → **L5a**. `cli/evidence.py`: 1234 RCLI → 1237 STARTMSG → 1237 REMOVE → **L6**. `retrieval/lexical.py` (1238 RANK, merged): never touched here.

Tracks: **Track A (start now, new files only):** L1, L2, L3 run in parallel, each owning only files it creates; merge order L1 → L2, L3. **Track B (after the other waves merge):** L5a as soon as STARTMSG and L1 are in (it can run beside L4: different files); then L4 → L5b → L6.

### File ownership (no two lanes that can run together own one file)

| File | Owner | Status |
|---|---|---|
| `src/cognia/retrieval/semantic.py`, `tests/retrieval/test_semantic.py` | L1 | new |
| `src/cognia/storage/semantic_store.py`, `tests/storage/test_semantic_store.py`, `tests/storage/bench_semantic_scan.py` (manual script, not collected) | L2 | new |
| `src/cognia/application/semantic_model.py`, `src/cognia/testing/semantic.py`, `tests/application/test_semantic_model.py`, `tests/application/test_semantic_live.py`, `tests/application/semantic_calibration.json` | L3 | new |
| `src/cognia/storage/publish.py`, `tests/storage/test_publish_semantic.py` | L4 | shared with 1238 ORDER, 1237 CAPTRUTH, REMOVE |
| `src/cognia/application/evidence_config.py`, `tests/application/test_semantic_config.py` | L5a | `evidence_config.py` shared with 1237 STARTMSG |
| `src/cognia/application/evidence.py`, `tests/application/test_semantic_search.py` | L5b | `evidence.py` shared with 1238 ORDER, 1237 CAPTRUTH/ORIGIN/REMOVE |
| `src/cognia/cli/evidence.py`, `tests/cli/test_kb_semantic.py` | L6 | shared with 1234 RCLI, 1237 STARTMSG/REMOVE |

**Messages and constants this wave changes, and the tests that grep them:** none of the existing strings change. `LEXICAL_ONLY` (`evidence.py:346`; tests `tests/application/test_guard.py:152-160`, `tests/cli/test_evidence.py:110`), `UNSUPPORTED_CAPABILITY` (`evidence.py:177,254,330,441`), `model: MISSING` (`evidence.py:534-535`; tests `tests/application/test_evidence.py:505`, `tests/cli/test_evidence.py:103`) and `model_profiles == ()` (`tests/application/test_evidence_config.py:54`, `tests/application/test_evidence.py:71`) are all kept byte-for-byte when `semantic` is None. They are therefore **not owned and not edited**; they are the regression guard (REQUIREMENTS §5) that each Track-B lane runs. New strings (`CHANNEL_UNAVAILABLE` safe messages, `SEMANTIC_*` codes, `sem.…` routing) exist nowhere in the repo today (grep of `src/` and `tests/` for `SEMANTIC_` and `semantic-` found nothing).

Regression guard command for L4–L6 (existing files, run, not edited): `tests/application/test_evidence.py tests/application/test_evidence_read.py tests/application/test_evidence_config.py tests/application/test_guard.py tests/cli/test_evidence.py tests/storage/test_publish.py`.

---

### SEMCORE — lane L1: pure functions for meaning search

| Row | Value |
|---|---|
| Owned | `src/cognia/retrieval/semantic.py`, `tests/retrieval/test_semantic.py` |
| Does | `SemanticSettings(profile_id, floor)` (frozen dataclass); `DEFAULT_FLOOR = 0.82`; `embed_text(body) -> str \| None` (strip one trailing `\r\n`/`\n`, blank → None, else `"passage: " + line`); `query_text(q) = "query: " + q`; `fingerprint(record: Mapping[str,str]) -> str` (sha256 of canonical JSON of the §2.1 fields, constants `max_length=512`, `text_rule="line-v1"`); `routing_label(fp, floor) -> "sem.<fp[:12]>.f<round(floor*1000):03d>"`; `apply_floor(rows, floor)`; `merge_topk(parts, k)` (sort `(-score, row_id)`); `chunks(rows, size)` (yields lists of at most `size` items in input order; `size < 1` → `ValueError`; used by L2 `read_batches` and L4's scan, N4); `fuse_channels(lexical, dense, lexical_keys)` = `fuse_ranked(…, limit=len(lexical)+len(dense))` followed by the one stable tie sort `(not exact_identifier, -score, evidence_unit_key not in lexical_keys, evidence_unit_key)` (DESIGN §5.1 step 6), returning the `FusedHit`s; the caller labels channels from `lexical_keys`. No I/O, no logging. |
| Requirements | F1 (settings type), F4 (fingerprint), F10, F11, F15 (label), F16, F17, F20 (text rule), N4 (merge) |
| Depends on | nothing (reads `retrieval/fusion.py` as is) |
| Parallel with | L2, L3 |
| Risk | R=2 (product code; ran with 1) |
| Size | S |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/retrieval/test_semantic.py tests/retrieval/test_fusion.py` |
| Rollback | delete the two new files; nothing imports them yet |

First red tests (all in `tests/retrieval/test_semantic.py`; on today's `dev` the whole file fails at import with `ModuleNotFoundError: No module named 'cognia.retrieval.semantic'`, so the table gives the failure each test would show once the module exists as an empty stub):

| Test | Setup → assertion | Expected failure on a stub / today's code |
|---|---|---|
| `test_embed_text_strips_newline_and_prefixes` | `embed_text("냉장고 문\r\n") == "passage: 냉장고 문"`; `embed_text("a\n") == "passage: a"`; `embed_text("  \r\n") is None`; `embed_text("") is None` | `ImportError`/`AttributeError`: `embed_text` missing |
| `test_fingerprint_changes_with_each_field` | base record of 10 fields; for each field, change it → fingerprint differs; same record twice → equal; field order in the dict irrelevant | `AttributeError: fingerprint` |
| `test_routing_label_matches_opaque_id` | `routing_label("3fa9c0d1b2e4" + "0"*52, 0.82) == "sem.3fa9c0d1b2e4.f820"`; `re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}", …)` | `AttributeError: routing_label` |
| `test_apply_floor_keeps_only_at_or_above` | rows scores `[0.9, 0.82, 0.8199, 0.1]`, floor 0.82 → ids of first two | `AttributeError` |
| `test_merge_topk_orders_by_score_then_id` | parts `[[("b",.5),("a",.5)],[("c",.9)]]`, k=2 → `[("c",.9),("a",.5)]` | `AttributeError` |
| `test_fuse_channels_one_group_two_votes` | lexical rows `[A]`, dense rows `[A, B]` → order `[A, B]`, A's score `== math.fsum([1/61, 1/61])`, B's `1/62`; A is flagged lexical, B dense-only | `AttributeError` |
| `test_fuse_channels_exact_identifier_first_and_deterministic` | lexical `[X(exact_identifier), Y]`, dense `[Y, X]` → X first; calling twice, and with the dense rows given in a different input order but same ranks, returns equal tuples | `AttributeError` |
| `test_merge_topk_chunk_limit` | a fake reader yielding 40,000 rows through the L1 helper `chunks(rows, 16384)` yields chunks of 16,384, 16,384, 7,232 in input order, never one > 16,384 (N4); `chunks([], 3)` yields nothing; `chunks(rows, 0)` raises `ValueError` | `AttributeError: chunks` |
| `test_fuse_channels_tie_prefers_literal` | lexical `[RankedRow(1, evidence_unit_key="z\|u9")]`, dense `[RankedRow(1, evidence_unit_key="a\|u1")]` (keyword argument: the second positional field is `canonical_ref`, `fusion.py:19-24`), `lexical_keys={"z\|u9"}` → both scores `== 1/61`; `fuse_channels` order `["z\|u9", "a\|u1"]`, while `fuse_ranked` on the same shards gives `["a\|u1", "z\|u9"]` (proves the tie rule is what orders them) | `AttributeError: fuse_channels` |

Hand walk (`test_fuse_channels_one_group_two_votes`): `fuse_ranked` groups rows by `("evidence", key)`; A has family ranks `{("lexical","fts"):1, ("dense", fp16):1}` → `fsum(1/61, 1/61) = 0.03278…`; B has `{("dense", fp16): 2}` → `1/62 = 0.01613`; sort key `(not exact, -score, key)` puts A first (`fusion.py:116-124`); the tie sort changes nothing here (scores differ). The "flagged lexical" part is computed by L1 from the input lexical id set, not by `fuse_ranked`, which returns no family (`fusion.py:37-43`).

Hand walk (`test_fuse_channels_tie_prefers_literal`): `fuse_ranked` groups `("evidence","z|u9")` with family `("lexical","fts")` rank 1 and `("evidence","a|u1")` with family `("dense", fp16)` rank 1; each scores `fsum([1/61])`; neither is exact; sort `(False, -1/61, ("evidence","a|u1"))` < `(False, -1/61, ("evidence","z|u9"))` → `a|u1` first. `fuse_channels` re-sorts with key `(False, -1/61, True, "a|u1")` vs `(False, -1/61, False, "z|u9")` → `z|u9` first. A stub without the tie sort fails the first-element assertion.

---

### SEMSTORE — lane L2: sidecar vector file

| Row | Value |
|---|---|
| Owned | `src/cognia/storage/semantic_store.py`, `tests/storage/test_semantic_store.py`, `tests/storage/bench_semantic_scan.py` (manual script; no `test_` prefix, so pytest never collects it) |
| Does | `write_sidecar(connect, path, meta, rows)`: creates `path.with_name(final.stem + "." + uuid + ".tmp")` through the passed-in `connect(path, *, create, root)` context manager (§6.2 step 4), writes `meta` and `vectors` in one transaction, closes, then `os.replace`; `read_meta(connect, path)`; `is_valid(meta, expected, count)`; `read_batches(connect, path, chunk=16384)` (through L1 `chunks`) yields one `{unit_id: memoryview(float32[dim])}` at a time (built from one joined `bytes` buffer, `memoryview.cast("f")`; little-endian host asserted, else `SemanticUnavailable`-free `ValueError("UNSUPPORTED")`); `lines_of(lexical_db, generation)` runs `SELECT u.unit_id, f.body FROM lexical_units AS u JOIN lexical_fts AS f ON f.rowid = u.row_id WHERE u.generation = ? ORDER BY u.row_id`; `remove_stale_tmp(directory, fp16)`. Takes `connect` as a parameter so the module never imports `publish.py` (no cycle). |
| Requirements | F3, F4, F5, N2 (no text in file), N3 (via `_connect`), N4, N5 (bench) |
| Depends on | L1 for `chunks`: the lane starts on a 6-line local `chunks` in `semantic_store.py` and replaces it by `from cognia.retrieval.semantic import chunks` before it merges; it merges only after L1 (§2); L4 later passes `publish._connect` |
| Parallel with | L1, L3 |
| Risk | R=2 (safety: crash behaviour, private paths) |
| Size | M |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/storage/test_semantic_store.py` |
| Manual bench (lead, once, not part of any pytest run) | `PYTHONPATH=<WT>/src <PY> tests/storage/bench_semantic_scan.py` (no model, CPU; prints seconds and file size for 1,000 and 100,000 rows) |
| Rollback | delete the three new files |

`tests/storage/test_semantic_store.py` uses a small `connect` built with `sqlite3.connect` (not the private-ACL machinery, which L4 tests cover) and `tmp_path`.

First red tests (today: `ModuleNotFoundError: No module named 'cognia.storage.semantic_store'`; on a stub: `AttributeError` as noted):

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_roundtrip_and_meta` | write 3 rows (dim 4 for the test) with meta; `read_meta` equals; `read_batches` yields 3 ids with the same floats; `is_valid` true for equal expected | `AttributeError: write_sidecar` |
| `test_crash_between_rows_leaves_no_final_file` | rows iterator raises on 2nd item → `pytest.raises`; final path absent; `.tmp` may exist; `remove_stale_tmp` deletes it | `AttributeError` |
| `test_incomplete_or_mismatched_meta_is_invalid` | `complete="0"`, wrong fingerprint, wrong `lexical_hash`, wrong `count`, wrong blob length → each `is_valid(...) is False` | `AttributeError` |
| `test_no_text_in_file` | after writing rows built from Korean lines, `sqlite3` dump of the file contains none of the line text and only the tables `meta`, `vectors` | `AttributeError` |
| `test_lines_of_returns_units_in_row_order_with_bodies` | a real `LexicalIndex` in memory (as `tests/retrieval/test_lexical.py` builds one) with 3 units incl. a blank line → `lines_of` returns 3 `(unit_id, body)` in order; the caller filters blanks via L1 `embed_text` | `AttributeError` |
| `test_read_batches_chunk_size` | 5 rows, chunk 2 → batches of 2,2,1 | `AttributeError` |


Manual script (not a test; the wave's one `live` test stays `test_real_e5_small`): `tests/storage/bench_semantic_scan.py` with a `main()` under `if __name__ == "__main__":` writes 1,000 and then 100,000 seeded random unit-norm 384-d rows into a sidecar in a temporary directory with `write_sidecar`, times `read_batches` + `scan_exact_dense` over all rows, prints seconds and file size, asserts nothing numeric, and deletes the directory (measurement M3, §4).

---

### SEMMODEL — lane L3: embedder, fake embedder, calibration, live test

| Row | Value |
|---|---|
| Owned | `src/cognia/application/semantic_model.py`, `src/cognia/testing/semantic.py`, `tests/application/test_semantic_model.py`, `tests/application/test_semantic_live.py`, `tests/application/semantic_calibration.json` |
| Does | `Embedder` protocol, `SemanticUnavailable(code)`, `open_embedder(settings, data_root)` per DESIGN §3.1 / ANALYSIS §3.1, public names only, in this order: `record = wiring.read_arm_pins(root, settings.profile_id)` → `artifact = SQLiteArtifactRegistry(BlobStore(root)).get(record["artifact_id"])` → `profile = ModelProfile(profile_id, artifact_id, engine="transformers", task="embedding", context_tokens=512)` → `engine = wiring.resolve_arm_engine(profile, artifact, data_root=root, device="cpu")` → load / embed / unload (the private `wiring._arm_profile` is not called); `wiring` and the engine are imported inside the function (`wiring.py:19` imports `huggingface_hub` at module top); adds `passage: `/`query: ` prefixes; fingerprint from pin record via L1); `FakeEmbedder`, `fake_opener`, `raising_opener` per DESIGN §8; the invented calibration file (≥ 30 paraphrase + ≥ 30 unrelated pairs, Korean/English/mixed); the one `live` test. Model root = the evidence `--data-root`, settled in DESIGN §2.3 with cited lines (install and evidence both take it from `--data-root`); no check task, no new config key. `wiring.py` is read, not changed. |
| Requirements | F2, F13 (error codes), F17, F20, N1, N2, N5; test rule 7 of the lead |
| Depends on | L1 for `SemanticSettings`/`fingerprint`: starts on a local stub, swaps to the L1 import before merging, merges only after L1 (§2) |
| Parallel with | L1, L2 |
| Risk | R=2 (safety: offline, no remote code, no leak) |
| Size | M |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/application/test_semantic_model.py` |
| Live (manual, once) | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m live --rootdir <WT> tests/application/test_semantic_live.py -s` (CPU, offline; skipped when the pin is absent) |
| Rollback | delete the new files; nothing else imports them |

First red tests (today: `ModuleNotFoundError` for `cognia.application.semantic_model` / `cognia.testing.semantic`):

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_fake_embedder_is_deterministic_and_unit_norm` | `FakeEmbedder({"food":0,"음식":0,"spoil":1,"상한":1})`; embed the same text twice → equal lists; `abs(norm-1) < 1e-6`; dimension 384 | `AttributeError`/import error |
| `test_fake_paraphrase_scores_high_and_unrelated_low` | cosine(`"Leaving food out will spoil it"`, `"냉장고 문을 열어 두면 음식이 빨리 상한다."`) ≥ 0.9; cosine with `"Store the receipts in the blue folder."` < 0.2 | same |
| `test_fake_fallback_is_orthogonal_to_concepts` | `f = FakeEmbedder(LEXICON)`; for `q` in `quantum banana protocol`, `x`, `zzz`: `f.embed_query(q)` has exactly one non-zero entry, at an index in 8–383; its dot product with every `f.embed_passages` vector of the four DESIGN §9 lines is exactly `0.0`; `FakeEmbedder({"a": 8})` and `FakeEmbedder(LEXICON, overrides={"b": -1})` raise `ValueError`; `f.embed_query("query: food") == f.embed_query("food")` (prefix removed, DESIGN §8) | same |
| `test_fake_failure_injection` | `FakeEmbedder(fail_on_batch=2)`; `embed_passages` of 40 lines in batches of 16 raises `SemanticUnavailable("SEMANTIC_FAILED")` on batch 2; `FakeEmbedder(on_batch=seen.append)` over the same 40 lines → `seen == [1, 2, 3]` | same |
| `test_open_embedder_unpinned_maps_to_code` | `data_root = tmp_path` (no pin file) → `pytest.raises(SemanticUnavailable)` with `.code == "SEMANTIC_UNPINNED"`; the exception text contains no path (`str(exc) == "SEMANTIC_UNPINNED"`) | same |
| `test_open_embedder_integrity_maps_to_code` | monkeypatch `wiring.read_arm_pins` to raise `LabError("INTEGRITY_FAILED", …)` → code `SEMANTIC_INTEGRITY` | same |
| `test_open_embedder_call_sequence` | monkeypatch `wiring.read_arm_pins` → returns `{"artifact_id": "a1", …}` and records `(root, "e5-small")`; monkeypatch `cognia.lab.artifacts.registry.SQLiteArtifactRegistry` with a fake whose `.get("a1")` returns an `InstalledArtifact`-shaped stub (`artifact_id="a1"`, `pinned=True`); monkeypatch `wiring.resolve_arm_engine` with a recorder returning a fake engine (`load`/`embed`/`unload`). `open_embedder(SemanticSettings("e5-small", 0.82), tmp_path)` then `embed_query("x")` → calls in order `read_arm_pins`, `registry.get("a1")`, `resolve_arm_engine`, `load`, `embed`, `unload`; the profile passed has `engine == "transformers"`, `task == "embedding"`, `context_tokens == 512`, `entry_file is None`, `quantization is None`; `device == "cpu"`; `wiring._arm_profile` is never called (patched to raise) | `ModuleNotFoundError`/`AttributeError: open_embedder` |
| `test_normal_suite_does_not_import_torch` | run in a subprocess with `-I`: import `cognia.application.semantic_model` and `cognia.testing.semantic`, call the fake; assert `"torch" not in sys.modules and "transformers" not in sys.modules` (N1) | same |
| `test_calibration_file_shape` | file has `paraphrase` and `unrelated` lists, each ≥ 30 pairs of non-empty strings, ≥ 5 Korean/English mixed; no pair equal to another | file missing → `FileNotFoundError` |
| `test_real_e5_small` (`live`) | DESIGN §8: dimension 384, unit norm, per-triple paraphrase > unrelated, rank equality across two builds, prints throughput and the two distributions | n/a (needs the real model; `NOT RUN` here) |

---

### SEMPUB — lane L4: publisher methods over pinned sidecars

| Row | Value |
|---|---|
| Owned | `src/cognia/storage/publish.py`, `tests/storage/test_publish_semantic.py`, `src/cognia/storage/semantic_store.py`, `tests/storage/test_semantic_store.py` |
| Lead note (2026-12-23, from the SEMSTORE and SEMMODEL reviews) | Also in this lane, small: `write_sidecar` removes its `.tmp` when writing or `os.replace` fails; `remove_stale_tmp` also removes the matching `-journal`, `-wal` and `-shm` files, and one file still open does not stop the clean-up; `read_meta` answers None for a damaged file; `is_valid` is False when an expected key is missing; all rows of one sidecar are written in one transaction; `write_semantic` refuses a vector whose length is not the pinned dimension. One test each in `test_semantic_store.py` (last one in `test_publish_semantic.py`), red first |
| Does | Adds to `Publisher` (all read-only on the manifest and on existing files): `semantic_targets(ctx, token, fp16, full_fp) -> tuple[SemanticTarget, ...]` (visible, verified artifacts; `has_valid_sidecar` via L2 `is_valid` against `artifact["lexical_hash"]` and the key); `read_lines(ctx, token, target)` (L2 `lines_of` on `lexical.sqlite` read-only; snapshot phase, DESIGN §6.2 step 1); `write_semantic(ctx, token, target, rows) -> "written" | "skipped"` for the write phase (§6.2 step 3), called by L5b under a **fresh** pin after embedding finished with no pin held; it re-checks in order: `_pinned(ctx, token)` not None (else `TimeoutError("UNAVAILABLE")`), key still in the pinned artifacts, `_allowed`, `_digest` + `_verified_and_intact`, `artifact["lexical_hash"] == target.lexical_hash` (any false → `"skipped"`, nothing written), then L2 `write_sidecar` with `_connect`, then the `_visibility_guard` pin re-check (`publish.py:883-891`). No pin renewal anywhere: `_PIN_TTL` is 1 min (`publish.py:36`) and no pin is held across embedding; `search_semantic(ctx, token, qvec, fp, k) -> SemanticLookup(hits, absent, stale)` per DESIGN §5.1 step 4 (order: `_allowed` → `_digest` → `_verified_and_intact` → sidecar → scan → merge → visibility re-check). `SemanticLookup.hits` are `(key, LexicalHit(unit_id, anchor), score)` where the anchor is read from `lexical_units.anchor` and checked `anchor["source"] == ref`. No change to `search_pinned`, `_manifest`, `_verified_and_intact`, `_VIEWS` or any hash. |
| Requirements | F3, F4, F5, F6 (no pin while embedding), F12, F14, F16, N3, N4 |
| Depends on | L1, L2; merge of 1238 ORDER (hard: adds `search_pinned(..., rank=None)` and `PinnedLookup.partial`; neither is on `dev` today, `publish.py:86-91`); 1237 CAPTRUTH, ORIGIN, REMOVE go first by merge order, and if one slips it rebases on L4 (§2 fallback) |
| Parallel with | L3 (different files); not with L5b/L6 |
| Risk | R=2 (authorization) |
| Size | M |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/storage/test_publish_semantic.py tests/storage/test_publish.py` |
| Rollback | revert the commit; sidecar files already written are inert (nothing reads them) |

Test setup follows `tests/storage/test_publish.py`/`conftest.py` (`publication_root`, `_publication_run`) to publish a source with a few lines, then a fake vector per unit.

First red tests (on `dev` + L1/L2, before L4: `AttributeError: 'Publisher' object has no attribute 'semantic_targets'`):

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_targets_list_only_visible_verified_artifacts` | two sources published, `visible` hides one → one target; damaged `lexical.sqlite` of the other → zero targets | `AttributeError` |
| `test_write_then_search_semantic_finds_nearest_unit` | write sidecar with 3 hand-made unit vectors; query vector equal to unit 2's → first hit is unit 2 with score ≈ 1.0, anchor equals the one in `lexical_units` | `AttributeError` |
| `test_hidden_source_file_is_never_opened` | two sources, one hidden; wrap L2 `read_meta`/`read_batches` with a spy; `search_semantic` → spy saw only the visible source's path; the result equals that of a store with only the visible source | `AttributeError` |
| `test_other_fingerprint_is_absent_not_scored` | sidecar written under fp A; search under fp B → `absent` lists the source, `hits == ()` | `AttributeError` |
| `test_sidecar_does_not_change_published_files` | hash `lexical.sqlite`, `wiki.md`, `dense.bin`, the manifest row and `Publisher.current` before/after `write_semantic` → all equal; `search_pinned` result equal | `AttributeError` |
| `test_recapture_new_key_ignores_old_sidecar` | write sidecar, recapture changed text (new key) → `semantic_targets` shows `has_valid_sidecar=False` for the new key | `AttributeError` |
| `test_stale_pin_returns_stale` | `monkeypatch.setattr(Publisher, "_pinned", lambda self, ctx, token: None)` as `tests/application/test_evidence.py:740` does → `SemanticLookup.stale is True` | `AttributeError` |
| `test_chunked_scan_equals_single_scan` | 40 vectors, chunk 16 vs 100 → same ordered ids | `AttributeError` |
| `test_write_semantic_after_ttl_rechecks_and_succeeds` | publisher opened with `now=lambda: clock[0]` (pattern of `tests/storage/test_publish.py:863-893`); phase 1: `with pin(...)`: `semantic_targets` + `read_lines`; `clock[0] += _PIN_TTL + timedelta(seconds=1)` (the "embedding"); phase 3: `current(...)`, fresh `with pin(...)`: `write_semantic(...) == "written"`; sidecar valid; `read_meta` lexical_hash equals the target's | `AttributeError` |
| `test_write_semantic_on_expired_pin_is_unavailable` | same clock; take the pin, advance `_PIN_TTL + 1 s` **inside** it, call `write_semantic` → `TimeoutError("UNAVAILABLE")`; no final sidecar file exists | `AttributeError` |
| `test_write_semantic_skips_when_lexical_hash_changed` | phase 1 target from capture 1; re-capture the same source with changed text (new key, `current` moves); phase 3 with a fresh pin on the new `current` → `"skipped"` (old key no longer in the pinned artifacts); a target whose `lexical_hash` is altered by `dataclasses.replace` on the same key → `"skipped"`; no sidecar written in either case | `AttributeError` |

Hand walk (`test_hidden_source_file_is_never_opened`): `search_semantic` must call `self._allowed(ctx, (ref,))` before building `staged` (like `search_pinned` `publish.py:867-868`); `visible` returns `()` for the hidden ref, so `continue` precedes `_staged`, `_connect` and any L2 call; the spy is never called with the hidden path. A faulty implementation that scores first and filters after the scan fails this test.

Hand walk (`test_write_semantic_after_ttl_rechecks_and_succeeds`): phase 1 `pin()` stores `expires = t0 + 60 s` (`publish.py:833`); the `with` exits and pops the token (`:837`). The clock moves to `t0 + 61 s`. Phase 3 `pin()` checks `current == generation` (`:830`, unchanged, nothing was published) and stores `expires = t0 + 121 s`; `write_semantic` → `_pinned` compares `now (t0+61) >= expires (t0+121)` → false, so it returns the artifacts (`:841`); key present, `_allowed`, digest, intact and `lexical_hash` equal → write; the guard compares the same `_Pin` object and `now < expires` (`:884`) → `"written"`. An implementation that keeps the phase-1 token instead fails: `_pinned` on a popped token returns None → `TimeoutError`. In `test_write_semantic_on_expired_pin_is_unavailable` the clock moves inside the one pin, so `now >= expires` at `:841` → None → `TimeoutError`, before `write_sidecar` runs.

---

### SEMCFG — lane L5a: config keys for meaning search

| Row | Value |
|---|---|
| Owned | `src/cognia/application/evidence_config.py`, `tests/application/test_semantic_config.py` |
| Does | `_FIELDS` stays (`evidence_config.py:19-22`); `_entry` (`:108-133`) changes its check at `:109` from "keys equal `_FIELDS`" to "`_FIELDS` ⊆ keys ⊆ `_FIELDS` ∪ {`semantic_profile`, `semantic_floor`}" and rejects the bad combinations of F1; the config object gets `.semantic` (`SemanticSettings \| None`, imported from L1); `model_profiles=()` (`:61`) and `render` (`:86-95`) unchanged; `provision` (`:150-167`) returns None for a bad entry, as for any bad key today. No `semantic_capture_hook` key (DESIGN §2.3: test-class attribute only). |
| Requirements | F1 |
| Depends on | L1 (for `SemanticSettings`); 1237 STARTMSG (edits `evidence_config.py`). Nothing else: no `evidence.py`, `publish.py` or model code is touched. |
| Parallel with | L2, L3, L4 (different files); not with STARTMSG |
| Risk | R=2 (config parse is the switch for the whole feature) |
| Size | S |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/application/test_semantic_config.py tests/application/test_evidence_config.py tests/application/test_evidence.py` |
| Rollback | revert the commit; nothing reads `.semantic` until L5b (`evidence.py` uses `getattr(config, "semantic", None)`) |

First red test (today: `ModuleNotFoundError: cognia.retrieval.semantic` at import; on `dev` + L1 the failure shown):

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_config_keys_parse_and_validate` | write config entries with both keys, with only `semantic_profile`, with a floor of `1.5`, with `semantic_floor` alone, with profile `"x"` → `.semantic` is `SemanticSettings("e5-small", 0.5)`, default floor, and `provision(...)` is None for the three bad ones; with neither key `.semantic is None` and `model_profiles == ()` | `_entry` rejects the extra keys (`evidence_config.py:109`: `fields.keys() != _FIELDS`) → `provision` returns None for the good cases too → assertion fails |

---

### SEMSVC — lane L5b: `hybrid` search, capture hook, `embed`, doctor

| Row | Value |
|---|---|
| Owned | `src/cognia/application/evidence.py`, `tests/application/test_semantic_search.py` |
| Does | (1) In `_search` (`evidence.py:328-340`), mode `hybrid` is accepted only when `getattr(config, "semantic", None)` is set, otherwise the existing `ValueError("UNSUPPORTED_CAPABILITY")` (`:329-330`). Hybrid goes to the **new** `_search_hybrid` (DESIGN §5.1): embed the query with no pin held, then one pin for `search_pinned` + `search_semantic`, floor, `fuse_channels`, cut to `limit` with `RESULT_TRUNCATED`, channel labels, warnings and `coverage.routing` per §7; `LEXICAL_ONLY` only when the dense part did not run. `_search_hits` (`:342-384`) keeps its signature and return shape; its two pure extracts `_lookup_check` (`:354-357`) and `_lookup_report` (`:365-383`) are shared with `_search_hybrid`. `_pack` (`:439-471`, caller at `:447`) is **not** changed: context stays literal. (2) `LocalEvidence.embed(scope_ids, namespace)` and `_embed_missing` per §6.2: snapshot pin → embed with no pin → fresh pin + `write_semantic` per target; the capture tail (after the publish and its failure check `:304-310`, before `ACCEPTED` at `:311`) calls the same helper when `getattr(config, "semantic_capture_hook", True)`, best effort, deadline-bounded, exceptions swallowed. (3) `_doctor` (`:519-538`): §7 "Doctor". The opener comes from `getattr(config, "semantic_opener", None)` or the real `open_embedder`; `semantic_model` is imported lazily. |
| Requirements | F2, F6–F16, F19, N1–N3, N6 |
| Depends on | L1, L3, L4, L5a; 1238 ORDER (hard); 1237 CAPTRUTH, ORIGIN, REMOVE (all edit `evidence.py`; first by merge order, rebase on L5b if one slips, §2 fallback). `_search_hits` and `_pack` are already on `dev` (1234 RHAND merged). **Re-read `_search`, `_search_hits`, `_capture`, `_doctor` after those merges; line numbers in this package are base-`dev` numbers.** |
| Parallel with | none that touch `evidence.py`; L6 waits |
| Risk | R=2 (authorization, core) |
| Size | L |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/application/test_semantic_search.py tests/application/test_evidence.py tests/application/test_evidence_read.py tests/application/test_guard.py` |
| Rollback | revert the commit; L5a's `.semantic` is then unread; sidecars on disk become inert |

Test host: a subclass `SemanticConfiguration(ServiceConfiguration)` in the new test file, importing `ServiceConfiguration`, `parse_lines`, `ingest_args`, `success` and the fixtures' pattern from `tests/application/test_evidence.py` and `publication_root` from `tests.storage.conftest` the way that file does (`test_evidence.py:28`). It sets `semantic = SemanticSettings("e5-small", 0.5)`, `semantic_opener = fake_opener(FakeEmbedder(LEXICON))`, and overrides `render` so unit ids are `u<start_byte>` for every line of the source. It defines its own `config`/`kb` fixtures (copies of `test_evidence.py:117-141` using the subclass), because the existing fixture hard-codes `ServiceConfiguration`. Requests are built with `cli_evidence._request(Namespace(...), id)` and `payload["mode"] = "hybrid"`, then `evidence.open_evidence(config.service_root).dispatch("search", req)`; ingestion uses `kb(ingest_args(...))`. `LEXICON` and the lines are the DESIGN §9 example.

The class also sets `semantic_capture_hook = True`; tests that need capture-time embedding off set `monkeypatch.setattr(SemanticConfiguration, "semantic_capture_hook", False)` (read by `evidence.py` as `getattr(config, "semantic_capture_hook", True)`, DESIGN §2.3; not a config-file key).

First red tests. Today's `dev` fails each at import (`ModuleNotFoundError: cognia.retrieval.semantic`); on `dev` + L1–L4 + L5a the failure shown applies:

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_hybrid_unconfigured_is_unsupported_and_never_opens_model` | plain `ServiceConfiguration` with an opener that raises `AssertionError`; ingest, then dispatch `hybrid` → `status == "FAILED"`, `error.code == "UNSUPPORTED_CAPABILITY"`; `exact` and `lexical` searches, `doctor`, `trace` return today's results and the opener is never called | passes today for the `hybrid` part (this is a **guard**, not a red test); listed to pin F2 |
| `test_embed_then_hybrid_finds_paraphrase_as_dense` | DESIGN §9 source (4 lines) ingested with semantic on and `semantic_capture_hook = False`; `LocalEvidence.embed(["local"], ns)`; hybrid query `How do I keep food from going bad?` → one hit: `unit_id == "u0"`, `channel == "dense"`, `target` equals the `lexical`-mode hit's target for the same line (obtained by `kb(("search","냉장고","--mode","fts"))`), `anchors == [that anchor]`, `LEXICAL_ONLY` not in warnings, `coverage["routing"].startswith("sem.")` | `AttributeError: 'LocalEvidence' object has no attribute 'embed'`; independent of it, `_search` raises `ValueError("UNSUPPORTED_CAPABILITY")` at `evidence.py:329-330` (mode `hybrid` not in `{"exact","lexical"}`) |
| `test_literal_hits_keep_citations_in_hybrid` | DESIGN §9 source, `embed`; query `receipts` (one part, so a full hit needs only that word, `lexical.py:105-110`); first `lexical`-mode search → `len(hits) == 1`, `unit_id == "u<start of line 2>"` (makes the test non-vacuous); hybrid with `top_k = 10` → exactly one hit with equal `(unit_id, target, anchors)` and `channel == "lexical"`; no `RESULT_TRUNCATED` (F9 a) | same as above (the `FAILED` result has no hits → `KeyError`/assert on `data`) |
| `test_truncation_is_the_only_way_a_literal_hit_disappears` | invented source, three lines: A `Check the ledger.`, B `The ledger is on the top shelf.`, D `장부는 금고 안에 있다.`; opener `fake_opener(FakeEmbedder({**LEXICON, "금고": 5}, overrides={"ledger": 5}))`; `embed`; query `ledger`. Setup asserts: `lexical`-mode hits `== [A, B]`; the query vector is one-hot at 5, D's too, A's and B's are fallback vectors (no concept key in them). `top_k = 2` → hybrid `unit_id`s `[A, D]`, B absent, `RESULT_TRUNCATED` in warnings; `top_k = 3` → `[A, D, B]`, no `RESULT_TRUNCATED` (F9 b) | `UNSUPPORTED_CAPABILITY` failure |
| `test_context_output_unchanged_with_semantic_on` | `SemanticConfiguration` with an opener spy; ingest; `r1 = context(service, query, 400, strict=False, budget=…)` using the request helpers of `tests/application/test_evidence_read.py` (`namespace=config.identity.namespace`); `embed`; `r2 = context(...)` → `r1 == r2` except `request_id`; `LEXICAL_ONLY` in both; opener call count unchanged by the two `context` calls (guard for REQUIREMENTS §5 item 4a: `_pack` is not changed) | guard: passes on `dev` + L1–L4 + L5a once `embed` exists; red today only through `AttributeError: embed` |
| `test_embed_longer_than_pin_ttl_finishes` | `semantic_capture_hook = False`; ingest first with the real clock; then `clock = [datetime.now(UTC)]`, `monkeypatch.setattr(evidence, "_now", lambda: clock[0])` (publishers are built per call with `now=_now`, `evidence.py:240`, so the patch reaches them); opener = `fake_opener(FakeEmbedder(LEXICON, on_batch=lambda n: advance(timedelta(minutes=2))))` where `advance(d)` does `clock[0] += d`; a source of 40 lines (3 batches); `embed` → `embedded == [id]`, `remaining == 0`, sidecar valid, total clock advance > `_PIN_TTL` | `AttributeError: embed`; an implementation that holds one pin across embedding raises `TimeoutError` (`publish.py:841`) |
| `test_nonsense_returns_nothing` | DESIGN §9 source, `embed`; setup asserts each line's fake vector has a non-zero entry in dims 0–7 (DESIGN §8 collision rule); query `quantum banana protocol` → `lexical`-mode hits `== []`; hybrid `hits == []`, `status == "OK"`, `routing` present | `UNSUPPORTED_CAPABILITY` failure |
| `test_hidden_source_changes_nothing` | two sources, `config.policy.denied_ref` set to the second (`test_evidence.py:48,53`), spy on `semantic_store.read_batches` → hits, ranks, warnings and coverage equal those of a store without the second source, and the spy never sees its path | `UNSUPPORTED_CAPABILITY` failure |
| `test_model_unavailable_gives_lexical_hits_and_warning` | opener = `raising_opener("SEMANTIC_UNPINNED")` → hits equal `lexical` mode's; warnings include `LEXICAL_ONLY` and `{"code": "CHANNEL_UNAVAILABLE", "ref": None, "safe_message": <§7 text>}`; `json.dumps(result)` contains neither `SEMANTIC_UNPINNED` nor any path | `UNSUPPORTED_CAPABILITY` failure |
| `test_sources_without_vectors_are_reported_per_source` | ingest with `semantic_capture_hook = False`, no `embed` → hybrid returns lexical hits and `CHANNEL_UNAVAILABLE` with `ref == source id`, no `routing` | `UNSUPPORTED_CAPABILITY` failure |
| `test_capture_embeds_best_effort` | semantic on, ingest → sidecar file exists for the new key; ingest again with the opener raising → capture still `ACCEPTED`, no sidecar | on dev+L1–L4+L5a: sidecar not created (`assert path.exists()`) |
| `test_backfill_needs_no_new_capture` | ingest with semantic off (plain config), then reconfigure on, `embed` → `Publisher.current` identical before/after; second `embed` reports `skipped` | `AttributeError: embed` |
| `test_order_survives_restart_and_rebuild` | hybrid result `r1`; new `open_evidence` instance → `r2 == r1`; delete the sidecars, `embed`, `r3 == r1` (hits only, ignoring `request_id`) | `UNSUPPORTED_CAPABILITY` failure |
| `test_doctor_reports_model_states` | pin ok / unpinned / integrity → `model` state `OK`/`MISSING`+`SEMANTIC_UNPINNED`/`FAILED`+`SEMANTIC_INTEGRITY`, extra `model_profile` check; semantic off → doctor equals today's | on dev+L1–L4+L5a: `model` stays `MISSING` (`evidence.py:534-535`) |
| `test_no_text_in_logs_or_stderr` | `caplog` DEBUG + `capsys` around ingest, `embed`, hybrid search, failing opener → neither the query nor any line text appears | passes only after the feature exists; red as `UNSUPPORTED_CAPABILITY`/attribute error today |

Hand walk (`test_embed_then_hybrid_finds_paraphrase_as_dense`): ingest → `_capture` publishes lexical index with unit ids `u<start>` from the subclass `render` (`evidence.py:323`: `unit_ids[span.start_byte]` in `_record_routes`). `embed` runs the three phases of DESIGN §6.2: snapshot (pin, `semantic_targets` returns the source's artifact, visible and verified, `read_lines` returns 4 units with key and lexical_hash, pin released); embed with no pin held (`embed_text` keeps all 4, none blank; fake vectors per DESIGN §9); write (fresh pin, `write_semantic` re-checks key and lexical_hash, equal → "written"). Hybrid: query embedded first (no pin), then one pin for the lexical call and `search_semantic`. Lexical (wave-1238 ORDER on base RANK): no literal hit (no unit id equals the query, `lexical.py:265-267`); `_query_parts` gives `how, do, i, keep, food, from, going, bad` (all non-Hangul → no particle stripping, `:76`); each clause is `body:"p" OR grams:"xp"` (`:94-95`) and `_compile` ANDs them (`:105-110`). The body words of the four lines (DESIGN §9) contain none of the eight parts, and the only `x`-gram in the index is `x10` (line 3, `gram_text` `:43-54`), so no clause matches any line → no full hit. Partial tier: every part has df = 0 → weight 0 → no partial hit. The test also asserts the `lexical`-mode result is `[]` (a pass/fail check of this walk, not a hedge). `search_semantic` scans 4 vectors: query → dims 0 (`food`) and 1 (`bad`), `(1,1)/√2`; line 1 → dims 0 (`음식`) and 1 (`상한`), same vector → cosine 1.0 ≥ 0.5; lines 2–4 lie on dims 2, 3, 4 → cosine 0, dropped by the floor. The dense shard has one row; `fuse_channels` returns it; the lexical key set is empty → channel `dense`.

Hand walk (`test_literal_hits_keep_citations_in_hybrid`): query `receipts` → one part, clause `body:"receipts" OR grams:"xreceipts"`; line 2's words include `receipts` → full hit (E = 1, L = 7), no other line matches; one distinct part → ORDER skips the partial tier → lexical `[line 2]`. Dense: query dim 2 (`receipt` ⊂ `receipts`), line 2 dim 2 → 1.0, others 0 → dense `[line 2]`. `fuse_channels`: one group `("evidence", key of line 2)` with two family ranks 1 → `fsum(1/61, 1/61)`; key in the lexical set → channel `lexical`; `target` is `_target(hit)` and `anchors` is `[anchor]` of the same line (DESIGN §5.1 step 7), as in lexical mode, so they are equal; 1 ≤ `top_k` → no truncation.

Hand walk (`test_truncation_is_the_only_way_a_literal_hit_disappears`): lexical: query `ledger`, one part; A (`check the ledger`, E = 1, L = 3) and B (`the ledger is on the top shelf`, E = 1, L = 7) are full hits, D has no `ledger` → ORDER's full key `(−E, L, …)` gives `[A, B]`; one part → no partial tier. Dense (`FakeEmbedder` DESIGN §8): `ledger` is an override → one-hot at 5; D contains `금고` → dim 5 → cosine 1.0; A and B contain no concept key and are not overrides → fallback dims ≥ 8 → cosine exactly 0 → dropped. Fused: A `1/61` (lexical rank 1), D `1/61` (dense rank 1), B `1/62` (lexical rank 2); A and D tie, `fuse_channels` puts the literal one first → `[A, D, B]`. `top_k = 2` cuts B → `RESULT_TRUNCATED`; `top_k = 3` keeps all three. The A-before-D order is fixed by the tie rule tested in L1 (`test_fuse_channels_tie_prefers_literal`).

---

### SEMWIN — lane L5c: a line is embedded with its neighbours

| Row | Value |
|---|---|
| Owned | `src/cognia/retrieval/semantic.py`, `src/cognia/storage/publish.py`, `tests/retrieval/test_semantic.py`, `tests/storage/test_publish_semantic.py`, `tests/application/test_semantic_search.py` |
| Does | DESIGN section 4, revision 2026-12-23, exactly. (1) `semantic.py`: a pure function `with_neighbours(rows, limit=600)` that takes `(unit_id, body)` rows of one source in order and returns `(unit_id, text)` for the non-blank ones; `TEXT_RULE = "near3-v1"`. (2) `publish.py`: only `Publisher.read_lines` changes; it returns the result of that function. `embed_text`, the `passage: ` prefix (exactly once), the batch loop in `evidence.py`, the citation, the floor and the joining stay as they are. |
| Tests | first, middle and last line; a single line; blank lines are skipped both as a line and as a neighbour; CRLF; a neighbour that would pass 600 characters is left out while the other one still comes in; a long line alone is returned whole; the text reaching the embedder starts with one prefix; the hit still cites the single line; a sidecar written under the old rule reads as not embedded; two sources never lend each other lines. |
| Not | No new setting, no change of the store schema, no heading logic, no migration. |

### SEMCLI — lane L6: command line

| Row | Value |
|---|---|
| Owned | `src/cognia/cli/evidence.py`, `tests/cli/test_kb_semantic.py` |
| Does | `--mode` choices become `("exact", "fts", "meaning")`; `_payload` maps `meaning` → `"hybrid"`; new subcommand `embed` (`operation="embed"`) with `_embed(args, request_id)` modelled on `_reindex` (`cli/evidence.py:132-182`): calls `facade.embed(scopes, args.namespace)`; `PermissionError` → `_failure(…, "DENIED", …)`; `ValueError("UNSUPPORTED_CAPABILITY")` → `_failure(…, "UNSUPPORTED_CAPABILITY", "Search by meaning is not enabled for this service.")`; `SemanticUnavailable` → `_failure(…, "UNAVAILABLE", "The model is not available. Install and pin it, then run again.", retryable=True)`; `TimeoutError` → `UNAVAILABLE` as in `_reindex`; success → `_result(request_id, "OK", {"embedded", "skipped", "failed", "remaining"}, None)` validated as `envelope.result` (`_dispatch`, lines 188-191); `_UnconfiguredFacade` gets `embed` returning `None` (→ `UNAVAILABLE` "No evidence facade is configured."); `run` exit code: 1 when `failed` or `remaining` non-empty (same rule as `reindex`, lines 219-221). |
| Requirements | F18, F6 (CLI), N2 |
| Depends on | L5b; 1234 RCLI; 1237 STARTMSG, REMOVE (all edit this file) |
| Parallel with | none |
| Risk | R=2 (product code) |
| Size | S |
| Focused | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m "not live" --rootdir <WT> tests/cli/test_kb_semantic.py tests/cli/test_evidence.py tests/application/test_evidence.py` |
| Rollback | revert the commit; `--mode meaning` and `embed` disappear, nothing else changes |

Test host: same `SemanticConfiguration` pattern as L5b (import it from `tests/application/test_semantic_search.py` or move the shared pieces into the new CLI test file; do not edit `tests/cli/test_evidence.py`).

First red tests (on dev + L1–L4 + L5a + L5b before L6):

| Test | Setup → assertion | Expected failure |
|---|---|---|
| `test_search_mode_meaning_maps_to_hybrid` | `kb(("search","How do I keep food from going bad?","--mode","meaning"))` with semantic on, after `embed` → code 0, one hit with `channel == "dense"` | argparse `error: argument --mode: invalid choice: 'meaning'` → `SystemExit(2)` (`cli/evidence.py:43`) |
| `test_embed_command_backfills_and_is_idempotent` | ingest with semantic off, switch on, `kb(("embed",))` → `data == {"embedded": [id], "skipped": [], "failed": [], "remaining": 0}`, exit 0; again → `embedded == []`, `skipped == [id]`, exit 0 | argparse: invalid choice `embed` → `SystemExit(2)` |
| `test_embed_without_semantic_config_fails_cleanly` | plain config; `kb(("embed",))` and `kb(("search","x","--mode","meaning"))` → status `FAILED`, `error.code == "UNSUPPORTED_CAPABILITY"`, exit 1, stderr empty (the `kb` fixture asserts `output.err == ""`) | argparse error as above |
| `test_embed_model_missing_is_unavailable_retryable` | `raising_opener("SEMANTIC_UNPINNED")` → `FAILED`, `UNAVAILABLE`, `retryable true` | argparse error |
| `test_embed_non_owner_denied` | identity role `"reader"` → `DENIED` | argparse error |
| `test_embed_exit_one_when_remaining` | opener fails for the second source (`fail_on_batch`) → `failed` has one id, exit 1 | argparse error |
| `test_cli_prints_no_query_or_line_text_to_stderr` | `capsys` over all above → `err == ""` | argparse error |

Hand walk (`test_search_mode_meaning_maps_to_hybrid`): `register` builds `search.add_argument("--mode", choices=("exact","fts"))` (`cli/evidence.py:43`), so argparse exits with code 2 before `run`; after the change `_payload` returns `"mode": "hybrid"`, `_dispatch` validates it against `search.request.schema.json:96-97` (`hybrid` is allowed) and calls `LocalEvidence.dispatch`.

---

## 2. Order of work

1. **Now, in parallel (new files only):** L1, L2, L3. L2 and L3 start on local stubs of the L1 names they use and swap them for the L1 import before review; merge order L1 → L2, L3. If L1 slips, L2 and L3 keep working but do not merge until L1 is in (the stubs never reach `dev`).
2. **When 1238 ORDER, 1237 CAPTRUTH, ORIGIN and REMOVE have merged (or, per the fallback below, ORDER only) and L1+L2 are in:** L4.
3. **When 1237 STARTMSG (evidence_config.py) and L1 are in:** L5a (1234 RHAND is already merged, ANALYSIS §6).
4. **When 1238 ORDER, 1237 CAPTRUTH/ORIGIN/REMOVE (evidence.py; or ORDER only, per the fallback below), L1–L4 and L5a are in:** L5b.
5. **When L5b, 1234 RCLI, 1237 STARTMSG/REMOVE are in:** L6.
6. Integration by the lead: full suite once, then the manual measurements (§4) and the live test.

**Merge order across waves on `evidence.py` and `publish.py`** (lead decision): wave-1238 ORDER → wave-1237 L3 CAPTRUTH → L4 ORIGIN → L6 REMOVE → this wave (L4, then L5b). Wave-1240 is placed as its own PLAN says (its line 25: `L1 ∥ 1238 ORDER → L2 CARRY → L3 VISBATCH → L4 SCOPE → L5 DOCTOR → L6 STAMP → (1237 CAPTRUTH → ORIGIN) → L7 INDEX → 1237 REMOVE → L8 LEDGER`); so wave-1240 L1–L7 land before this wave. Wave-1240 L8 and this wave both come after 1237 REMOVE and do not order each other: whichever is ready first merges, the other rebases (re-reading the `evidence.py`/`publish.py` lines it cites).

**Fallback when a predecessor slips:** this wave waits for 1238 ORDER only (its lexical shard is ORDER's `search_pinned(..., rank=...)`, DESIGN §5.1). If any other predecessor above (1237 CAPTRUTH/ORIGIN/REMOVE, wave-1240 lanes) is not merged when L4/L5b are ready, L4/L5b merge after ORDER and the late lanes rebase onto them, re-running this wave's focused tests. Same rule for `evidence_config.py` (L5a ahead of a late 1237 STARTMSG, STARTMSG rebases) and for `cli/evidence.py` (L6 needs only L5b; late RCLI/STARTMSG/REMOVE rebase).

## 3. Review checklist per lane (R=2 lanes get an independent reviewer)

- No change to a hash, manifest key, `_VIEWS`, `_FIELDS`-based tests or an existing message.
- `_allowed` before any read of a vector file; `_visibility_guard` re-check after the scan.
- Every path goes through `publish._connect(..., root=root)`; no new listener, no network import (`socket`, `urllib`, `requests`, `huggingface_hub`) in the new modules (grep in the lane's tests).
- No `logging`, `print` or f-string of query/line text outside the existing CLI printer.
- `torch`/`transformers` imported only inside `open_embedder`.

## 4. Measurements (manual, once, by the lead after integration; results go into `docs/DECISIONS.md` with the floor)

| # | What | How | Replaces |
|---|---|---|---|
| M1 | Embedding throughput and RAM on the dev CPU | `test_real_e5_small` prints lines/s for 1,000 invented lines, batch 16, and peak RSS | ANALYSIS §5 "50–300 lines/s", "0.5–1 GB" (assumed) |
| M2 | Model load seconds and query-embed ms | same test | "1–3 s", "20–60 ms" (assumed) |
| M3 | Scan and read time for 1,000 and 100,000 vectors from the sidecar | manual script `PYTHONPATH=<WT>/src <PY> tests/storage/bench_semantic_scan.py` (not collected by pytest: no `test_` prefix; not a `live` test) | "≈1.1 s", "0.2–0.5 s" (extrapolated/assumed) |
| M4 | Floor | calibration printout of `semantic_calibration.json` (DESIGN §5.3) | `DEFAULT_FLOOR = 0.82` (assumed) |
| M6 | Pin verification cost per call (cold and warm file cache) | time `wiring.read_arm_pins(root, "e5-small")` once right after a reboot (cold) and twice more (warm), on the dev machine with the real pin | DESIGN §4 "≈0.34 s sha256 in memory + read not measured" |
| M5 | End-to-end 1,000-line source: `kb embed` then `kb search --mode meaning`, wall seconds | manual run on an invented 1,000-line file | DESIGN §4 table |

## 5. NOT RUN in producing this package

No test, no Pyright, no model, no network, no GPU, no git command (denied in this run; base commit read from `.git/refs/heads/dev`), no full suite. Every file:line was read from the base tree. Every number marked "assumed" is unmeasured.
