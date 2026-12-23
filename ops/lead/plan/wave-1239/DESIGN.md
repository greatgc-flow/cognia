# Wave 1239 — Search by meaning (opt-in, CPU, offline) — DESIGN

Base: cognia `dev` as checked out on 2026-12-23 (`.git/refs/heads/dev` = `a584734276533e31df7814556c6e6b17c9b39389`; the first round cited `d673f5c`, the stale entry in `.git/packed-refs`). Nothing in cognia was changed. IDs `F1…F20`, `N1…N6` are in REQUIREMENTS; `G1…G13` are in ANALYSIS §4. The base already contains wave-1234 RHAND (`_search_hits`, `_pack`) and wave-1238 RANK (`lexical.py:113-138` `QueryPlan`/`plan_query`/`unit_facts`, `:300-349` `full_facts`/`part_counts`/`part_rowids`/`facts_for`, `retrieval/ranking.py`); every cite this round touches was re-read on it. Wave-1238 ORDER and wave 1237 are not merged and will move lines in `evidence.py` and `publish.py`; lanes re-read the file after those merges and use the function names below, not the numbers. Merge order and the fallback when a predecessor slips: PLAN §2. Lane names: `L5a` = SEMCFG (config only), `L5b` = SEMSVC (service); a bare `L5` below means `L5b`.

## 1. Shape in one picture

```
config (2 optional keys) ──► SemanticSettings(profile_id, floor)            [evidence_config.py, L5a]
                                   │
model install (existing) ──► pin file <data_root>/qw2/pins/e5-small.json   [wiring.read_arm_pins]
                                   │ opener (L3): pin check → TransformersEngine(cpu_embedding) → Embedder
                                   ▼
publish/backfill (L4,L5b) ─ snapshot pin → embed (no pin) → fresh pin + re-check per artifact ─►
                                    projections/<key>/semantic-<fp16>.sqlite   [sidecar, L2]
                                   │
search hybrid (L5b, _search_hybrid): embed query, then pin ─► lexical lookup (as today) ─┐
                         └► per visible artifact: sidecar scan ─► floor ─► top-k ─┤
                                                     fuse_channels (fuse_ranked + literal-first tie) ◄──────┘ ─► hits + routing
context (_pack): unchanged, literal only
```

No new contract, no new port, no new process. The published snapshot, its manifest, its hashes and `lexical.sqlite` are never written by this wave (ANALYSIS G1: nothing in `src/` lists or hashes other files in `projections/<key>/`).

## 2. Data

### 2.1 Fingerprint (the "exact model profile")

`fingerprint = sha256(canonical_json(record)).hexdigest()` where `record` is the pin record that `wiring.read_arm_pins` returns and verifies (`wiring.py:174-221`) reduced to: `repo_id, revision, asset_sha256, tokenizer, pooling, prefix, normalize, dimensions, device, runtime`, plus two constants owned by this wave: `max_length = 512` and `text_rule = "line-v1"` (what is embedded, §4). Any change of model files, revision, pooling, prefix, dimension, torch/transformers version or text rule gives a new fingerprint and therefore a new file name. Short forms: `fp16 = fingerprint[:16]` (file name), `fp12 = fingerprint[:12]` (routing label). The fake embedder reports a fixed record `{"repo_id": "fake/embedder", "revision": "v1", …, "dimensions": "384"}` through the same function, so the fingerprint code path is the one tested.

Rule: a vector file is used only when its `meta.fingerprint` equals the full requested fingerprint. The 16-hex name is a locator, not the check.

### 2.2 Sidecar file

Path: `<service root>/projections/<generation key>/semantic-<fp16>.sqlite`, where the folder is the one `Publisher._staged(root, key).lexical_path.parent` already names (`publish.py` `_staged`). Opened only with `publish._connect(path, root=root)` (N3).

```sql
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID;
-- k in: schema ("1"), fingerprint (64 hex), generation_key, lexical_hash (artifact["lexical_hash"]),
--       dimension ("384"), count (decimal), complete ("1")
CREATE TABLE vectors(unit_id TEXT PRIMARY KEY, vec BLOB NOT NULL) WITHOUT ROWID;   -- 384 × float32 little-endian = 1,536 B
```

No text, no anchor, no query is stored (N2). The sidecar is valid only when all of: `meta.complete = "1"`; `meta.fingerprint` equals the requested one; `meta.generation_key` equals the artifact key; `meta.lexical_hash` equals the artifact's `lexical_hash`; `meta.count` equals `COUNT(*)`; every `vec` has length `4 × dimension`. Any failure is "no vectors" for that source (never an error to the user, §6). The `lexical_hash` binding means a re-captured source (new key, new hash) can never read an old sidecar, and a restored or tampered `lexical.sqlite` invalidates it.

Which lines get vectors: every unit in `lexical_units` of the artifact's generation whose line, after removing a trailing `\r\n` or `\n`, contains a non-whitespace character. Blank lines are units in the lexical index (ANALYSIS §1) but get no vector, so they can never be a dense hit.

### 2.3 Configuration

Two optional keys in the evidence config file that `evidence_config._entry` reads (`evidence_config.py:19-22` closed set `_FIELDS`, `:109` check). L5a changes that check from "keys equal `_FIELDS`" to "`_FIELDS` ⊆ keys ⊆ `_FIELDS` ∪ {`semantic_profile`, `semantic_floor`}".

| Key | Type | Meaning |
|---|---|---|
| `semantic_profile` | string, only `"e5-small"` today (`wiring._EMBEDDINGS`, `wiring.py:56-59`) | Switches search by meaning on for this service root. |
| `semantic_floor` | float, 0 < x < 1; optional | Cosine floor (§5). Absent → the default constant `DEFAULT_FLOOR` in `retrieval/semantic.py`. |

`SemanticSettings(profile_id: str, floor: float)` is a frozen dataclass in `retrieval/semantic.py` (L1) so L3 and L5 can import it without touching `evidence_config.py`. `load_local_config(...)` returns an object with `.semantic` (`SemanticSettings | None`). `evidence.py` reads `getattr(config, "semantic", None)`, because the `LocalConfig` Protocol (`evidence.py:53-65`) and the test `ServiceConfiguration` (`tests/application/test_evidence.py:65-114`) have no such attribute and must keep working unchanged. `semantic_floor` without `semantic_profile`, unknown profile, non-float or out-of-range floor → the config is unusable (`provision` returns None, `evidence_config.py:150-167`), the same as any bad key. Capture-time embedding (§6.1) is switched by the attribute `semantic_capture_hook`, read as `getattr(config, "semantic_capture_hook", True)`. It is **not** a config-file key (the installed `_LocalEvidenceConfig` never has it, so installed services always embed at capture); tests turn the hook off with the class attribute `semantic_capture_hook = False` on their test configuration.

**Model root = the evidence `--data-root` (settled, no open check).** The model is found where the existing install path puts it: pin `<data_root>/qw2/pins/e5-small.json`, verified by `read_arm_pins(data_root, "e5-small")`. Both sides take that path from the same `--data-root`:
- **Install writes under it.** `cli/main.py:38-45` `_service(args)`: `root = Path(args.data_root)` → `build_service(root, …)`; `wiring.py:674` `root = prepare_data_root(requested.absolute())` → `:684` `BlobStore(root)` → the registry the install job uses; the job writes the pin at `wiring.py:527-528` (`blobs = self.registry.store`; `path = _pin_path(blobs, profile.profile_id)`), and `_pin_path` is `blobs.root / "qw2/pins/{profile_id}.json"` (`:153-156`).
- **Evidence reads under it.** `evidence_config.load(data_root)` (`evidence_config.py:136-143`) → `wiring.load_evidence_config(data_root)` (`wiring.py:641-661`), `requested = data_root.resolve()` (`:646`), and `provision` returns the entry whose `service_root` equals `requested` (`evidence_config.py:157-165`). So the evidence service root **is** the `--data-root`, and `open_embedder(settings, self._service_root)` calls `read_arm_pins(root, …)`, which builds `BlobStore(data_root.absolute())` and the same `_pin_path` (`wiring.py:174-179`).
- `.absolute()` (install, pin read) and `.resolve()` (evidence config) differ only when the root path goes through a link; both name the same folder, so the pin file is the same file. No `semantic_model_root` key (§10).

## 3. Components

| New file | Lane | Content |
|---|---|---|
| `src/cognia/retrieval/semantic.py` | L1 | `SemanticSettings`, `DEFAULT_FLOOR`, `embed_text(line) -> str \| None`, `fingerprint(record) -> str`, `routing_label(fp, floor) -> str`, `apply_floor(rows, floor)`, `merge_topk(parts, k)`, `fuse_channels(lexical, dense, limit)`. Pure: no I/O, no model, no logging. |
| `src/cognia/storage/semantic_store.py` | L2 | `write_sidecar(connect, path, meta, rows)` (temp file + atomic replace), `read_meta`, `valid(meta, expected)`, `read_batches(path, chunk)`, `lines_of(lexical_db, generation)`. Takes the `_connect` function as a parameter, so it does not import `publish.py` (no import cycle). |
| `src/cognia/application/semantic_model.py` | L3 | `Embedder` protocol, `SemanticUnavailable(code)`, `open_embedder(settings, data_root)` (real), `EmbedderOpener` type. |
| `src/cognia/testing/semantic.py` | L3 | `FakeEmbedder`, `fake_opener`. |

Shared files changed (after the other waves): `storage/publish.py` (L4), `application/evidence.py` (L5b), `application/evidence_config.py` (L5a), `cli/evidence.py` (L6). `retrieval/lexical.py` is **not** touched; `lines_of` runs its own read-only SQL on `lexical_units JOIN lexical_fts ON lexical_fts.rowid = u.row_id` (the same join as `lexical.py:239-263`, `285-288`).

### 3.1 Embedder protocol (L3)

```python
class Embedder(Protocol):
    fingerprint: str                       # full 64-hex, from §2.1
    dimension: int                         # 384
    def embed_passages(self, lines: Sequence[str]) -> list[list[float]]: ...   # adds "passage: "
    def embed_query(self, text: str) -> list[float]: ...                       # adds "query: "
    def close(self) -> None: ...
EmbedderOpener = Callable[[SemanticSettings], Embedder]     # raises SemanticUnavailable(code)
```

Injection: `LocalEvidence` takes the opener from `getattr(config, "semantic_opener", None)`; when absent it uses `lambda settings: open_embedder(settings, self._service_root)`. Normal tests put a fake opener on their `ServiceConfiguration` subclass (the same seam the test host already uses for `model`, `tests/application/test_evidence.py:83`), so the CLI path `main(argv)` runs unchanged. The real adapter wraps `TransformersEngine.load(profile, artifact)` / `.embed(model, texts)` / `.unload(model)` (`transformers_engine.py:245, 427, 466`) obtained through `wiring.resolve_arm_engine(profile, artifact, data_root=…, device="cpu")` (`wiring.py:87-98`, returns `TransformersEngine(data_root, cpu_embedding=(pooling, dimensions))`). The `profile` and `artifact` come from this exact public sequence (ANALYSIS §3.1 shows why each step passes): `root = data_root.absolute()`; `record = wiring.read_arm_pins(root, settings.profile_id)`; `artifact = SQLiteArtifactRegistry(BlobStore(root)).get(record["artifact_id"])`; `profile = ModelProfile(profile_id=settings.profile_id, artifact_id=artifact.artifact_id, engine="transformers", task="embedding", context_tokens=512)`; `engine = wiring.resolve_arm_engine(profile, artifact, data_root=root, device="cpu")`; `model = engine.load(profile, artifact)`. The private `wiring._arm_profile` is not called. The fingerprint (§2.1) is computed from `record`. It adds the prefixes itself (the engine adds none; the pin carries them as `prefix` JSON, `wiring.py:57`). Offline and no remote code come from the engine (`local_files_only=True`, `trust_remote_code=False`, ANALYSIS §3) and are not re-implemented. `ProfileRegistry.verify_and_load` is not used (ANALYSIS G3: its RAM check fails with `_EvidenceHost.probe`'s `ram_free_bytes=0`).

Error mapping inside `open_embedder` (the only place that may touch `torch`/`transformers`; imported lazily so that nothing imports them unless an embedder is opened):

| Cause | `SemanticUnavailable.code` |
|---|---|
| `LabError` code `UNPINNED` from `read_arm_pins` (no pin file, or pin not pinned) | `SEMANTIC_UNPINNED` |
| any other `LabError`, `OSError`, `ImportError`, `RuntimeError`, `ValueError` while pinning, loading or embedding | `SEMANTIC_INTEGRITY` (hash or pin mismatch) or `SEMANTIC_FAILED` (load/run failure) |

The exception text is dropped: `SemanticUnavailable` carries only the code. Callers (L5) never put it in a response beyond the fixed safe messages in §6.

## 4. Unit size: one vector per line, read with its neighbours

**Revision 2026-12-23 (lane SEMWIN), after the benchmark in ANALYSIS section 10.** One vector per line and the citation of that line stay. The embedded text is now the line with the nearest non-blank line before and after it, so the text below about `line-v1` describes the first version. Exact rule `near3-v1`:
- For every non-blank line: its text without the line ending; then the previous neighbour is put before it if the total stays at or below 600 characters; then the next neighbour is put after it under the same limit. Parts are joined with one line feed and the line itself is never cut or left out. Characters are Python `len`; joining line feeds are not counted.
- Neighbours come from the same source generation only, so authorization does not change. A source is always embedded as a whole, so an edited line needs no extra bookkeeping.
- `TEXT_RULE = "near3-v1"` changes the fingerprint. Vectors made by `line-v1` are never read; such a source counts as not embedded.
- Accepted cost: about 2.7 times the embedding time. A hit can be the neighbour of the line that carries the meaning.
- If the first build of a large store proves too slow, the measured next step is one vector for every second line with two neighbours on each side.

Decision: **embed one line per vector**; the citation is that line. Reasons, in order of weight:

1. **The citation is the line** (`_target(hit)`, `evidence.py:93-97`, anchor = one line). A window vector would match text that is not the cited text; the user would open a line that does not say what matched. One vector per cited unit keeps "found by meaning" honest.
2. **Authorization and rank stay per unit.** A window around a line crosses neighbour lines of the same source only, so it would be safe, but it makes N vectors depend on neighbours: editing one line changes up to w vectors, and a hit's `unit_id` would be ambiguous (which line in the window?).
3. **Cost is linear in lines, not lines × w.** With a window of 3 the embedding cost per line is about 3× the tokens; the assumed 50–300 lines/s (ANALYSIS §5) would fall to roughly 17–100.
4. **Short lines are the weak case, and the floor handles it.** A one-word line such as `OK` is a poor vector. The floor (§5) drops its weak matches; the lexical channel still finds it by text. We accept lower recall on very short lines in the first slice.
5. **Reversible.** `text_rule = "line-v1"` is part of the fingerprint. A later window rule (`"win3-v1"`) gives a new fingerprint and a new file with no migration and no change of citation.

Embedded text, exactly: `line = body.removesuffix("\r\n").removesuffix("\n")`; if `line.strip() == ""` → no vector; else `"passage: " + line`. Query: `"query: " + query`. The query is embedded as given by the user (no rewriting). Lines longer than the model's `max_length = 512` tokens are truncated by the tokenizer; the citation still names the whole line.

Time and disk (computed from ANALYSIS §5; **measured** items are from the D8 bench, the rest **assumed** and measured by PLAN §Measurements):

| | 1,000 lines | 100,000 lines |
|---|---|---|
| Disk (`vec` 1,536 B + id ≈50 B + ~5% pages) | ≈1.7 MB (computed) | ≈167 MB (computed) |
| Backfill/capture embedding at 50–300 lines/s | 3–20 s (**assumed**) | 6–33 min (**assumed**) |
| Search: scan | ≈10 ms (**measured**, 1,000 rows) | ≈1.1 s (extrapolated from 11 µs/row at 3,000, **measured** basis) |
| Search: read BLOBs | ≈5 ms (assumed) | 0.2–0.5 s (assumed) |
| Search: pin verification (`read_arm_pins`) | ≈0.34 s sha256 of ≈470 MiB (**measured by the lead**, in memory) + one cold or cached read of the same bytes (**not measured**, M6) per CLI call | same |
| Search: model load + query | 1–3 s + 20–60 ms per CLI call (assumed) | same |

**Pin verification cost and where it runs.** `read_arm_pins` ends with `registry._validate_files(artifact)` (`wiring.py:220`). For each model file that calls `store.cached(file)`, which always runs `store.digest(blob)` — a full chunked sha256 read of the blob (`store.py:211-229`, `registry.py:84-87`). The second digest of the view file is skipped because the view is a hardlink to the blob (`install.py:259`, so `os.path.samefile` at `registry.py:86` is true). Net: **one sha256 pass over the ≈470 MiB of weights per `read_arm_pins` call**. Decision (simple, no cache): the check runs in exactly these places —
- `kb search --mode meaning`: once per CLI call, before the pin (§5.1 step 2); ≈0.34 s + read on top of model load.
- `kb embed` and the capture hook: once per run (one opener call per run, not per source or batch).
- `doctor` with semantic on: runs the same `read_arm_pins` (no model load), so a semantic doctor costs the same ≈0.34 s + read (§7). Semantic off: no call, cost unchanged.
- `exact`, `lexical`, `context`, `trace`: never (no opener call, F2).
No cache of a "verified" flag: a cache would need its own invalidation on file change, which is what the hash is for. A long-lived host (MCP/web, later wave) opens once and keeps the embedder, so it pays once per process.

## 5. Search sequence, fusion and cut-off

### 5.1 Search (`mode = "hybrid"`, L5; the CLI sends this for `--mode meaning`)

1. `_search` (`evidence.py:328-340`): `views == ["evidence"]` is required as today. `mode == "hybrid"` with `semantic is None` → `ValueError("UNSUPPORTED_CAPABILITY")`, unchanged from today (`:329-330`, F2). `exact` and `lexical` take today's path with no model call.
   - **Helper split (second caller).** `_search_hits` (`:342-384`) has two callers: `_search` (`:333-334`) and `_pack` (`:447`, which forces `mode="lexical"` at `:445-446`). `_search_hits` keeps its signature and return shape and stays the only path for `exact` and `lexical` (hybrid without semantic never reaches it: `:329-330` raises first). Hybrid with semantic set goes to a **new** private helper `_search_hybrid(ctx, snapshot, payload, limit)`, called only from `_search`; it returns `(hits, lexical_keys, coverage, warnings, status)`. **Context stays literal**: `_pack` is not changed and never calls the opener, so `context` output is identical with semantic on (REQUIREMENTS §5 item 4a; guard test `test_context_output_unchanged_with_semantic_on`, PLAN L5b).
   - Two pure extracts from `_search_hits`, moved verbatim: `_lookup_check(found, payload)` (the raises `:354-357`, called right after the pin closes) and `_lookup_report(found, query, warnings) -> (coverage, status)` (partition/legacy reporting `:365-383`, called after the cut). `_search_hits` and `_search_hybrid` call both at the same points, so the warning order stays `LEXICAL_ONLY` (only when present), `RESULT_TRUNCATED`, `PARTITION_UNAVAILABLE`, legacy. Boundaries by code, not by line: `_lookup_check` = the `stale` and `missing` raises; `_lookup_report` = the partition loop and the legacy warning loop; `rank=`, `first_partial` and `CANDIDATE_UNDERFILL` stay in `_search_hits`. The capture hook runs after the lease and store `with` blocks of `_capture` have closed. This is a pure extract: the existing read tests (`tests/application/test_evidence_read.py`) are the regression guard.
2. Open the embedder **before** the pin: `try: emb = self._opener(settings) except SemanticUnavailable: emb = None`. A model that cannot open means "literal only" (step 8). The query vector is computed once: `qvec = emb.embed_query(query)`; failure → `emb = None`.
3. `with publisher.pin(ctx, snapshot, view="evidence") as token:` (`publish.py:828`), taken **after** the query is embedded, so only reads run under the 1-minute pin (`_PIN_TTL`, `publish.py:36`). Inside the **same** pin, run exactly the lexical-mode call — after wave-1238 ORDER that is `publisher.search_pinned(ctx, token, query, rank=Ranking(limit, source_order))` with the same `limit` and `origins`-based `source_order` as `lexical` mode — and then `publisher.search_semantic(ctx, token, qvec, fingerprint, k)` (L4). Same pin means one snapshot for both channels (G12).
4. `search_semantic`, per artifact of the pinned manifest, in this order (the order is the authorization rule):
   a. `if not self._allowed(ctx, (ref,)): continue` — before any file is opened, so a hidden source changes neither order nor counts (F12);
   b. `_digest(key)` and `_verified_and_intact(staged, artifact)` exactly as `search_pinned` does (`publish.py:869-875`); failure → the artifact is already reported by `search_pinned`'s `missing`; the semantic read skips it silently;
   c. open the sidecar; invalid or absent → append the ref to `absent`, continue;
   d. read rows in batches of ≤16,384 as `{ "<key>|<unit_id>": memoryview(float32[384]) }` in a 1-tuple (the vectorized path of `scan_exact_dense`, ANALYSIS §3), call `scan_exact_dense(qvec, profile_id=fingerprint[:16], dimension=384, authorized_ids=set(batch), read_batches=lambda *_: (batch,), limit=k)`;
   e. `merge_topk` over all batch results: sort by `(-score, row_id)`, keep `k`;
   f. re-check after the scan, as `search_pinned` does (`with self._visibility_guard():` pin unchanged and unexpired, `_allowed` again, `publish.py:883-891`); a changed pin → stale (same `UNAVAILABLE` path as today).
5. `apply_floor`: drop every candidate with `score < floor`. Applied **before** fusion, so a weak dense hit cannot become a vote.
6. `fuse_channels(lexical, dense, lexical_keys)` builds two `RankedShard`s and calls `fuse_ranked(…, limit=len(lexical)+len(dense))` (`limit=0` is accepted, `fusion.py:97-124`); `_search_hybrid` then takes `matches[:limit]` and emits `RESULT_TRUNCATED` when more remain, as `_search_hits` does today (`evidence.py:362-364`).
   - Lexical shard: `RankedShard(("lexical", "fts"), "lexical", "fts", rows)`, rows = `found.hits` **in the order ORDER returns them** (literal-ID hits by (S, B, U); full hits — units matching **every** query part, because `_compile` ANDs the clauses, `lexical.py:105-110` — by (−E, L, S, B, U); then ORDER's partial hits, which exist only when the query has ≥ 2 distinct parts, the full tier underfills `limit`, and a part has weight > 0; wave-1238 DESIGN §2-§3), no re-sort, `rank = position` (1-based). Partial hits are lexical hits (channel `lexical`). The `CANDIDATE_UNDERFILL` marker ("Hits from rank N on …") is **not** emitted in hybrid: fusion interleaves the tiers, so "from rank N on" would be false; `RankedRow(rank, evidence_unit_key=f"{key}|{unit_id}", anchors=(hit.anchor,), exact_identifier=(unit_id == query))`.
   - Dense shard: `RankedShard(("dense", fingerprint[:16]), "dense", fingerprint[:16], rows)`, rows sorted by `(-score, key, unit_id)`, `rank = position`; `exact_identifier=False`; same `evidence_unit_key` and `anchors=(anchor,)` (the anchor is read from `lexical_units.anchor` by `unit_id`, checked `anchor["source"] == ref` as in `publish.py:880`).
   - A unit in both shards is one group (same `evidence_unit_key`); `fuse_ranked` sums `1/(60+rank)` per family with `math.fsum` (`fusion.py:118`) and orders by `(not exact_identifier, -score, group key)` (`fusion.py:119-120`).
   - **Tie rule (literal first).** A dense rank-1 hit and a lexical rank-1 hit both score `1/61`, and the group key alone would order them by string. `fuse_channels` therefore applies one stable sort to `fuse_ranked`'s output: `(not exact_identifier, -score, evidence_unit_key not in lexical_keys, evidence_unit_key)`. Equal scores put a unit the literal channel found before a dense-only unit; the rest is unchanged. Example: lexical `[z|u9]`, dense `[a|u1]` → `fuse_ranked` alone gives `a|u1, z|u9`; `fuse_channels` gives `z|u9, a|u1`. This is the only sort after fusion (F10; L1 `test_fuse_channels_tie_prefers_literal`).
7. Channel label per hit: `"exact"` if `unit_id == query`, else `"lexical"` if `(key, unit_id)` is in the lexical id set, else `"dense"`. `FusedHit` does not carry its families (ANALYSIS §3), so the caller keeps the set. Hit dict: `{"unit_id", "target": _target(hit), "partition": "evidence", "channel", "rank", "anchors": [anchor]}`. A dense hit uses the same `unit_id`, `target` and `anchors` as the literal hit for that line would have, so a user can trace and read it the same way.
8. Warnings and coverage: see §6. `coverage.routing = routing_label(fp, floor)` when the dense part ran.

### 5.2 Which hits are "found by meaning"

`channel: "dense"` is the CKS channel for a semantic hit (`rev5_base.schema.json:181-182`, `search.request.schema.json:96-97` list `dense` and `hybrid`). A literal hit that meaning also found keeps `exact`/`lexical`. No new field is added: the contract is frozen.

### 5.3 The floor and how it is chosen without a private question set

- **Mechanism:** cosine similarity (normalized dot, what `scan_exact_dense` returns) must be `≥ floor`. Without any candidate above the floor the dense shard is empty; with no lexical hit either, `hits == []`, status `OK` (F11).
- **Candidate count:** `k = min(2 × limit, 200)` per query, where `limit = min(top_k, budget.max_items)` (`evidence.py:334`). The cut never depends on other users' sources.
- **Kept after measuring (ANALYSIS section 10):** 0.82 was the best of 0, 0.82 and 0.84 over both ways of asking. It lowers noise; it does not detect questions without an answer.
- **Starting value (assumed):** `DEFAULT_FLOOR = 0.82`. For `multilingual-e5-small` cosine values for unrelated text sit high (known to bunch in about 0.7–0.9, ANALYSIS §7), so a floor near the middle of that band is the safe direction: it favours returning nothing over returning noise.
- **Calibration rule (no private set):** a committed, invented calibration file `tests/application/semantic_calibration.json` holds ≥ 30 paraphrase pairs (Korean–Korean, English–English, Korean–English) and ≥ 30 unrelated pairs, all written for this purpose. The `live` test embeds them with the real model and **prints** the two score distributions. Rule: `floor = round_up_to_0.01(max(unrelated scores))` if that is below `min(paraphrase scores)`; if the distributions overlap, `floor = round_up_to_0.01(percentile_95(unrelated scores))` and the overlap is recorded as a known recall loss. The result replaces `DEFAULT_FLOOR` in one commit with the printed numbers in the commit message. The live test asserts only the property the rule gives (all invented unrelated pairs below the final floor, ≥ 80% of paraphrase pairs above), never an exact number, and no question from any private set is read or run.
- **Per-install override:** `semantic_floor` in the config. A private comparison therefore changes one recorded key, and the answer says which value was used (`coverage.routing`, §7).

### 5.4 Determinism and floating point (F16, F17)

- Same stored vectors, same query vector, same floor, same lexical order → the same hit list. Sources: `scan_exact_dense` is numpy float32 with a 1e-9 tie margin re-scored by `math.fsum` and ordered by id (ANALYSIS §3); `merge_topk` sorts by `(-score, row_id)`; `fuse_ranked` uses `fsum` and a total order ending in the group key.
- Rebuild: with `FakeEmbedder` (pure Python, no torch) rebuilt sidecars hold identical `(unit_id, vec)` rows (F17); the file bytes are not promised (SQLite page layout), so tests compare `SELECT unit_id, vec … ORDER BY unit_id` rows, not the file hash.
- Real model: vectors are floats from torch on CPU. Same pinned runtime (`transformers/<v>+torch/<v>` is in the fingerprint) on the same CPU gives the same vectors in practice, but bit equality across thread counts or CPU types is **not** promised. What is promised: if the stored vectors are equal, order is equal. If a rebuilt vector differs in the last bits, the rank can change only between candidates whose scores differ by less than that error. The live test asserts rank equality across two builds on one host, not bit equality.
- Chunk boundaries are a deterministic function of the stored rows (16,384 per batch), so the chunked scan and merge are reproducible; a tie within 1e-9 that straddles a chunk boundary is resolved by the merge (`-score, row_id` on the float scores) rather than by one fsum pass. This is the only place where chunking can differ from a single pass; the behaviour is fixed, not random.

## 6. Publish, backfill, crash

### 6.1 When vectors are made

| Moment | Who | Notes |
|---|---|---|
| **After a capture is published** (best effort) | `LocalEvidence._capture` tail (L5), calls the same `_embed_missing` as `kb embed` | Runs only with semantic on, an opener that works and `getattr(self._config, "semantic_capture_hook", True)` true (§2.3; tests set it `False`). Stops at `deadline_at − 2 s` (N6). Any exception is swallowed and the capture still returns today's result (F7). |
| **`kb embed`** (explicit) | CLI (L6) → `LocalEvidence.embed(scope_ids, namespace)` (L5) | The backfill for sources published before the switch-on. No capture, no manifest change (F6). Re-run completes anything left. |

Vectors are never made at search time (search reads only).

### 6.2 `_embed_missing` (L5, uses L4 `Publisher` methods)

The pin TTL is one minute (`_PIN_TTL`, `publish.py:36`; set at `pin()` `:833`, checked by `_pinned` `:839-854`), and CPU embedding of one large source can take longer. So **no pin is held while the model runs**: the work is split into a snapshot phase, an embed phase and a write phase, and the write phase takes a fresh pin and re-checks everything the snapshot phase saw.

0. **Gate.** `LocalEvidence.embed(scope_ids, namespace)` has the same gate as `legacy_paths` (`evidence.py:183-210`, gate `:187-190`): owner role only, scopes inside the granted set, namespace equal, else `PermissionError("DENIED")`; `semantic is None` → `ValueError("UNSUPPORTED_CAPABILITY")`; opener failure → `SemanticUnavailable` propagates to the CLI as `UNAVAILABLE` (retryable). It builds its `Publisher` with `self._publisher("search")` (`evidence.py:223-242`), so the `visible` callback applies `_allowed` **and** `resolve_source`, the same visibility as a search: a source the owner cannot see by search is not embedded.
1. **Snapshot phase (pin held, reads only).** `current = publisher.current(ctx, view="evidence")`; `with publisher.pin(ctx, current, view="evidence") as token:` → `publisher.semantic_targets(ctx, token, fingerprint)` gives, for each **visible** artifact (the `_allowed` check first, same as search) that passes `_verified_and_intact`, a `SemanticTarget(key, source_ref, lexical_hash, path, has_valid_sidecar)`; for each target without a valid sidecar, `read_lines(path, key)` → the embeddable lines in `row_id` order. The pin is released at the end of the `with`. Reads only: well under the TTL (the 100k-row read is measured by the L2 manual script, N5).
2. **Embed phase (no pin).** `embed_passages` in batches of 16 (the profile's batch, ANALYSIS §3) per target. The capture hook checks `deadline_at − 2 s` between batches (N6); `kb embed` has no deadline. Nothing in the publisher is touched, so the time taken here cannot expire anything.
3. **Write phase (fresh pin per target).** `current = publisher.current(ctx, view="evidence")`; `with publisher.pin(ctx, current, view="evidence") as token:` (`pin()` itself raises `NotFound` if `current` moved between the two calls; that is caught and treated as "retry this target once, then `remaining`") → `publisher.write_semantic(ctx, token, target, rows)` (L4), which in order:
   a. `self._pinned(ctx, token)` is not None, else `TimeoutError("UNAVAILABLE")`;
   b. the target key is still in the pinned manifest's artifacts, `_allowed(ctx, (ref,))` still holds, `_digest(key)` + `_verified_and_intact` pass, and `artifact["lexical_hash"] == target.lexical_hash`; any of these false → return `"skipped"` (the source was re-captured, removed or hidden while the model ran; it counts in `remaining` and its rows are discarded);
   c. `write_sidecar(…)` (step 4);
   d. `with self._visibility_guard():` the same pin re-check as `search_pinned` (`publish.py:883-891`); changed → `TimeoutError("UNAVAILABLE")` (the sidecar just written is complete and bound to its key and `lexical_hash`, so it is still correct if read later).
   Each write is one sidecar plus a short re-check, far below the TTL, and every target gets its own pin, so total run time does not matter.
4. `write_sidecar`: create `semantic-<fp16>.<uuid>.tmp` next to the final name through `_connect(..., root=root)`; create tables; insert all rows and every `meta` key with `complete="1"` in one transaction; commit; close (`_connect` sets no WAL, `publish.py:358-367`, so no side files remain); `os.replace(tmp, final)` (the tmp path goes through `_connect` with `root=root`, which qualifies its folder and refuses links, `publish.py:294-345`). The final name therefore only ever holds a complete file; the `complete` flag and the `count` check are a second guard against an external half copy.
5. A `TimeoutError("UNAVAILABLE")` in step 3 stops the command with the sidecars written so far (each complete) and reports `remaining`; a re-run completes the rest. Tests: L4 `test_write_semantic_after_ttl_rechecks_and_succeeds`, `test_write_semantic_skips_when_lexical_hash_changed`, `test_write_semantic_on_expired_pin_is_unavailable`; L5b `test_embed_longer_than_pin_ttl_finishes`.
6. Report: `{"embedded": [source ids], "skipped": [ids that already had valid vectors], "failed": [{"id", "code"}], "remaining": n}`; `remaining` counts visible artifacts still without a valid sidecar.

### 6.3 What a crash leaves

| Crash point | State left | What happens next |
|---|---|---|
| Before/during embedding | nothing, or a `.tmp` file with the final name absent | Search reports the source as "absent" (§7); the next `_embed_missing` deletes stale `semantic-<fp16>.*.tmp` for that key, then rewrites. |
| After commit, before `os.replace` | a complete `.tmp` file | Same as above; it is discarded and rebuilt (no half trust). |
| After `os.replace` | complete final file | Used. |
| Capture published, process killed before the hook | published snapshot without sidecar | Same as "absent"; `kb embed` completes it. |

The published generation, manifest, `lexical.sqlite`, `wiki.md` and `dense.bin` are byte-identical before and after any of these (F5): the code never opens them for writing.

### 6.4 Re-capture and removal

A re-captured source gets a new generation key and a new folder; its old sidecar belongs to the old key and is never read for the new one (§2.2 binding). A source removed by wave-1237 REMOVE leaves the manifest, so its sidecar is never read; the file stays on disk like its `lexical.sqlite` does (ANALYSIS §6).

## 7. Errors, warnings, statuses

All warnings use the existing `WarningCode` values; the only new ones in practice are `CHANNEL_UNAVAILABLE` rows (already in the enum, `common.schema.json:106`). `status` stays `OK`/`PARTIAL` by today's rule (partition coverage). Semantic gaps never change status, because the literal partition is complete.

| Case | `hits` | warnings | `coverage.routing` | status |
|---|---|---|---|---|
| Semantic off, mode `exact`/`lexical` | as today | `LEXICAL_ONLY` | absent | as today |
| Semantic off, mode `hybrid` | — | failure `UNSUPPORTED_CAPABILITY` as today (`evidence.py:329-330`) | — | `FAILED` |
| On, model fine, all visible sources have vectors | fused | none of `LEXICAL_ONLY`; may have `RESULT_TRUNCATED`, `PARTITION_UNAVAILABLE` as today | `sem.<fp12>.f<floor×1000, 3 digits>` | `OK`/`PARTIAL` |
| On, model unavailable (opener raised, or query embed failed) | exactly the `lexical` mode hits | `LEXICAL_ONLY` + one `{"code": "CHANNEL_UNAVAILABLE", "ref": null, "safe_message": "Search by meaning is unavailable: the model is not installed or failed verification. Literal results only."}` | absent | `OK` |
| On, model fine, some visible sources have no valid sidecar | fused over the sources that have vectors, lexical over all | per source `{"code": "CHANNEL_UNAVAILABLE", "ref": <source id>, "safe_message": "Search by meaning skipped this source: run `kb embed`."}`, one summary row (`ref: null`, `"<n> sources: …"`) above 100 total warnings, same rule as `evidence.py:376-383` | present | `OK` |
| On, model fine, **no** visible source has a sidecar | lexical hits | the per-source rows as above, `LEXICAL_ONLY` | absent (dense part did not run) | `OK` |
| `strict` is true and the semantic part is incomplete | — | — | — | `INCOMPLETE_COVERAGE` is for partition loss only; semantic absence does not trigger it (kept out of scope, §10) |
| Pin stale or expired during either read | — | — | — | `UNAVAILABLE` exactly as today (`evidence.py:354-355`) |

`routing` format check: `sem.3fa9c0d1b2e4.f820` matches `^[A-Za-z0-9][A-Za-z0-9._:-]{0,255}$` (`common.schema.json:7-10`) and `routing` is already an optional `coverage` property (`search.result.schema.json:243-245`).

Safe messages are constants; no exception text, query, path or line is ever interpolated into a warning, a log or stderr (N2). No new module logs.

### Doctor (L5)

With `semantic is None`: byte-identical to today (`model: MISSING`, `evidence.py:534-535`). With it on: `model` becomes `OK` when `read_arm_pins` succeeds (no model load; this is the full file-hash check, ≈0.34 s sha256 + one read of ≈470 MiB per `doctor` call, §4 — doctor does not skip or cache it, because "OK" must mean the files hash to the pin), `MISSING` + `detail_code: "SEMANTIC_UNPINNED"` when there is no pin, `FAILED` + `detail_code: "SEMANTIC_INTEGRITY"` when the pin or files differ; an extra check `{"check": "model_profile", "required": false, "state": "PASS"|"FAIL"}`.

## 8. Fake embedder and tests (L3, used by every normal test)

`FakeEmbedder(concepts: Mapping[str, int] = LEXICON, overrides: Mapping[str, int] = {}, *, fail_on_batch: int | None = None, on_batch: Callable[[int], None] | None = None)` in `cognia.testing.semantic`, dimension 384. The 384 dimensions are split in two disjoint ranges:
- **Dims 0–7: concept and override dims.** The constructor raises `ValueError` if any value in `concepts` or `overrides` is outside 0–7.
- **Dims 8–383: fallback dims** (376 of them), used only by the fallback below.

Vector of one text `t` (the raw line or query; if a caller passes it with a leading `passage: ` or `query: `, the fake removes that prefix first, so the prefix is never matched):
1. If `t` is a key of `overrides`: one-hot at `overrides[t]` (exact string match; used for a **query** whose vector must not follow its words, PLAN L5b `test_truncation_is_the_only_way_a_literal_hit_disappears`).
2. Else lower-case `t`; for each key of `concepts` that occurs in it as a substring, add 1 to dimension `concepts[key]` (several keys, in Korean and English, may share one dimension — that is how it "knows" a paraphrase). If any dimension is non-zero: normalize to unit length.
3. Else (no concept matched): one-hot at dimension `8 + int.from_bytes(sha256(t.encode("utf-8")).digest()[:8], "big") % 376`.

Guarantees, each by construction: every vector has unit norm; a fallback vector and any concept/override vector have disjoint supports, so their cosine is **exactly 0**, below every allowed floor (0 < floor); two fallback vectors have cosine exactly 1 if they share the bucket and exactly 0 otherwise. **Collision handling:** two unrelated fallback texts share a bucket with probability 1/376, which would give a spurious cosine 1. Tests therefore never rely on two fallback texts being apart: any test query that must find nothing (`quantum banana protocol`, F11) uses the fallback only when **no line of its store** does, i.e. every line in that store matches a concept or override — then the query's cosine is 0 against every line by the disjoint-support rule, whatever bucket it lands in. L3's `test_fake_fallback_is_orthogonal_to_concepts` asserts this (and the 0–7 range check); L5b's `test_nonsense_returns_nothing` asserts in its setup that each of its store's lines has a non-zero concept dim. `fingerprint` comes from the fixed fake record (§2.1). Failures are injectable: `FakeEmbedder(fail_on_batch=2)` raises `SemanticUnavailable("SEMANTIC_FAILED")`; `FakeEmbedder(on_batch=callback)` calls `callback(batch_number)` (1-based, same numbering as `fail_on_batch`) before each passage batch (used to advance a fake clock past `_PIN_TTL`, PLAN L5b `test_embed_longer_than_pin_ttl_finishes`); `fake_opener(embedder)` and `raising_opener(code)` are the openers. Normal tests monkeypatch no model module; a guard test asserts `"torch"` and `"transformers"` are not in `sys.modules` after the semantic suite imports (when they were not before).

One `live` test, `tests/application/test_semantic_live.py::test_real_e5_small`, `@pytest.mark.live` (marker at `pyproject.toml:43-44`), skipped without the pin file: opens the real embedder, embeds the invented calibration set, checks dimension 384, unit norm within 1e-3, paraphrase > unrelated for every invented triple, rank equality across two builds, prints throughput and the two distributions (§5.3).

## 9. Worked example (invented lines; cosines exact under the fake embedder of §8, floor 0.50)

Source `kitchen-notes.txt`, published, four lines (line endings omitted):

```
1: 냉장고 문을 열어 두면 음식이 빨리 상한다.
2: Store the receipts in the blue folder.
3: 회의는 매주 화요일 오전 10시에 시작한다.
4: Leaving the oven on overnight wastes power.
```

Test lexicon (`LEXICON`): concept 0 = {food, 음식}, concept 1 = {spoil, bad, 상한, 상하}, concept 2 = {receipt, 영수증}, concept 3 = {meeting, 회의}, concept 4 = {power, 전기, 전력}. Vectors: line 1 → `(1,1)/√2` on dims 0,1 (`음식`, `상한` in `상한다`; `상하` does not occur); line 2 → dim 2 (`receipt` in `receipts`); line 3 → dim 3 (`회의` in `회의는`); line 4 → dim 4 (`power`). Every line matches a concept, so none uses a fallback dim (§8).

Lexical rules used (wave-1238 ORDER on RANK's `_compile`, which ANDs one clause per query part, `lexical.py:105-110`): a line is a **full** hit only if it matches **every** part; the partial tier needs ≥ 2 distinct parts and a part with weight > 0. Each query below is chosen so that its lexical result does not depend on weights: one part (no partial tier), or parts that occur in no line (df = 0 → weight 0 → no partial hit). Words per line (`words()`, `lexical.py:38-40`): line 1 `냉장고 문을 열어 두면 음식이 빨리 상한다`; line 2 `store the receipts in the blue folder` (L = 7); line 3 `회의는 매주 화요일 오전 10시에 시작한다`; line 4 `leaving the oven on overnight wastes power`. The `grams` column holds only Hangul bigrams and `x`-prefixed non-Hangul parts of mixed words (`gram_text`, `:43-54`): line 3 has `x10`, lines 2 and 4 have none.

| Query | Lexical (lexical-mode call) | Dense (cosine ≥ 0.50) | Fused result |
|---|---|---|---|
| `How do I keep food from going bad?` | parts `how, do, i, keep, food, from, going, bad`; clause `body:"p" OR grams:"xp"` (`:94-95`); no line has any of them as a word and no `x`-gram equals `xhow`…`xbad` → no full hit; every df = 0 → every weight 0 → no partial hit | line 1: query dims 0,1 (`food`, `bad`) → cosine **1.0**; lines 2–4: 0 | 1 hit, line 1, `channel: "dense"`, dense rank 1, score `1/61`; no `LEXICAL_ONLY`; `routing = sem.<fp12>.f500` |
| `receipts` | one part; line 2 has the word `receipts` → full hit, E = 1; one part → no partial tier → `[line 2]` | line 2: dim 2 → **1.0**; others 0 | 1 hit, line 2, `channel: "lexical"`; one group, ranks 1 + 1, score `fsum(1/61, 1/61)`; same `unit_id`/`target`/`anchors` as the `lexical` mode answer |
| `회의` | one 2-char Hangul part, no particle stripping (only words ≥ 3 chars, `:76`); clause `grams:"회의" OR body:"회의"*` (`:99-100`); line 3 has gram `회의` and word `회의는` → full hit, E = 1 → `[line 3]` | line 3: dim 3 → **1.0** | 1 hit, line 3, `channel: "lexical"`, score `fsum(1/61, 1/61)` |
| `meeting` | one part; no line has the word, no `xmeeting` gram → `[]` | line 3: dim 3 → **1.0** (English query, Korean line) | 1 hit, line 3, `channel: "dense"`, score `1/61` |
| `quantum banana protocol` | three parts, none in any line → no full hit; all df = 0 → no partial | query matches no concept → fallback dim ≥ 8 → cosine **0** with every line (each line is on dims 0–4) | `hits: []`, status `OK`, `routing` present |
| any query, model removed | as `lexical` mode | — | same hits, `LEXICAL_ONLY` + `CHANNEL_UNAVAILABLE` (ref null) |

Avoided on purpose: `Where do the receipts go?` (first round). `_compile` ANDs its five parts, so line 2 is **not** a full hit; with N = 4 units ORDER would make line 2 a **partial** hit (`receipts` df 1 → w = ln(1 + 3.5/1.5) ≈ 1.204 = F; `the` df 2 → 2·df = N → w 0; the rest df 0), so the example would rest on the weight formula. Likewise `회의 시간이 언제야` would be a partial hit only (`시간`, `언제야` are in no line).

Authorization case: a second source `private.txt` with the line `Food spoils fast in a hot kitchen.` is hidden by the visible callback. Query 1 returns the same single hit with the same rank and warnings as a store where `private.txt` was never captured, and the spy on the sidecar reader shows no open of `private.txt`'s file.

## 10. Rejected options (one line each)

- **Embed windows of 3 lines:** citation would not match the matched text and cost ≈3×; kept as a future fingerprint (`text_rule`).
- **Store vectors in `dense.bin`:** it is hashed into the generation id (ANALYSIS §2); filling it changes snapshots and breaks every published source.
- **Vectors inside `lexical.sqlite`:** changes `lexical_hash`, forces re-verification and breaks "published snapshot is immutable".
- **A new manifest key for sidecars:** touches `publish_capture` identity and the shared `publish.py` hot path for no gain; the file-name binding is enough.
- **One shared vector DB for all sources:** one source's removal or authorization would need row-level deletes and filters; per-artifact files keep "hidden source never opened".
- **A vector database or ANN index:** forbidden by the lead; the exact numpy scan is measured fast enough (§4).
- **Embedding at search time:** a search would write or be slow; reads only the snapshot.
- **Required embedding inside capture (fail capture on model error):** a missing model would break capture; best effort plus `kb embed` instead.
- **Reuse `HybridRetriever`:** needs `MaterializationResult`/`ViewUnitMap`/`ProfileSpec` the installed service has none of (ANALYSIS §3); only `fuse_ranked` and `scan_exact_dense` are reused.
- **Use `ProfileRegistry.verify_and_load`:** RAM probe is 0 in `_EvidenceHost` (ANALYSIS G3).
- **Load the model through `sentence_transformers` or any new dependency:** `TransformersEngine` is already pinned, offline, safetensors-only.
- **Rerank or rewrite the query:** out of scope by the lead.
- **Relative cut-off ("top 20% of best score"):** returns something for nonsense; an absolute floor can return nothing.
- **Floor tuned on a private question set:** forbidden; the invented calibration file and the printed distributions replace it.
- **Add a `semantic_model_root` key:** not needed — install and evidence take the model root from the same `--data-root` (§2.3, cited lines).
- **Make semantic absence fail `strict`:** `strict` is about partition coverage (`evidence.py:356-357`); kept unchanged, to be decided with MCP/web.
- **New CKS operation for `kb embed`:** contract change; instead a facade method like `legacy_paths` (`cli/evidence.py:132-182`), result validated as `envelope.result` only.
