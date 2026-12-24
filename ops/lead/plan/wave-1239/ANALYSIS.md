# Wave 1239 — Search by meaning — ANALYSIS

Base `dev` = `a5847342` (`.git/refs/heads/dev`, 2026-12-23; the `d673f5c6` entry in `.git/packed-refs`, used in round 1, is stale). Paths are under `cognia/src/cognia/` unless they start with `tests/`, `docs/` or `contracts/`. Everything below was read at that base. Nothing was run.

## 1. How a query travels today

1. `cli/evidence.py:40-45`: `kb search <q> --mode {exact,fts} --top-k N`. Then `_payload` (`:61-65`) maps `fts` to `"lexical"`, and `_request` (`:81-93`) adds a 30 s deadline, `max_items` 200 and snapshot `latest`. The request is checked by `cks.validate_request` (`:199`).
2. `application/evidence.py:142-173`: `LocalEvidence.dispatch` (`:142-143`) calls `execute`, which hands the request to `Facade`, which checks policy and epoch. `resolve_pin` (`:159-164`) turns `latest` into the current evidence generation through `Publisher.current(ctx, view="evidence")`.
3. `_search` (`evidence.py:328-340`) and its helper `_search_hits` (`:342-384`, already on `dev`: wave-1234 RHAND has merged):
   - `_search` raises `UNSUPPORTED_CAPABILITY` unless the mode is `exact` or `lexical` (`:329-330`), then calls `_search_hits(ctx, snapshot, payload, min(top_k, max_items), "search")` (`:333-334`).
   - `_search_hits` always adds `LEXICAL_ONLY` (`:346`).
   - It pins the generation (`:352`) and calls `publisher.search_pinned` (`:353`). The pin closes after `:353`.
   - Stale or nothing searched → `UNAVAILABLE` (`:354-355`); partition loss with `strict` → `INCOMPLETE_COVERAGE` (`:356-357`); mode `exact` keeps only unit_id==query (`:359-360`).
   - It sorts hits by (unit_id≠query, per-artifact rank, key, unit_id) (`:361`), cuts them at `limit` (`:362`) and adds `RESULT_TRUNCATED` (`:363-364`), `PARTITION_UNAVAILABLE` (`:365-375`) and the legacy `CHANNEL_UNAVAILABLE` warnings (`:376-383`, collapsed above 100 at `:372`/`:378`). It returns `(list[LexicalHit], coverage, warnings, status)` (`:343`, `:384`).
   - `_search` gives channel `exact` or `lexical` (`:335-337`).
   - **Second caller:** `_pack` (the `context` route, `:439-471`) builds its own payload with `"mode": "lexical"` forced (`:445-446`) and calls `_search_hits(..., "context")` (`:447`); it then reads each hit's passage (`_passage`, `:420-425`). So any change to `_search_hits`'s signature, return shape or lexical behaviour also changes `context`. This wave leaves `_search_hits` untouched (DESIGN §5.1).
4. `Publisher.search_pinned` (`storage/publish.py:856-891`) works per artifact of the pinned manifest (the current artifact plus the "carried" ones, `:852-853`):
   - It checks `_allowed(ctx, (ref,))` before opening anything (`:867`). Hidden sources are skipped silently.
   - Then `_digest(key)` and `_verified_and_intact` (`:436-451`), which hashes `wiki.md`, `dense.bin` and `lexical.sqlite`.
   - Then `LexicalIndex.lookup` (`retrieval/lexical.py:263-291`): an exact unit id first (`:265-267`), then the FTS match of `_compile(query)` (`:278-285`), which is the **AND** of one clause per query part (`:105-110`), ordered by bm25 with whole-word hits first (`:286-289`). So today a multi-word query matches only lines that contain every part. Wave-1238 RANK (merged: `plan_query`, `unit_facts`, `full_facts`, `part_counts`, `part_rowids`, `facts_for`, `:113-138`, `:300-349`) adds the facts; wave-1238 ORDER (not merged) uses them to order full hits by (−E, L, …) and to add a partial tier only for ≥ 2 distinct parts with weight > 0 (wave-1238 DESIGN §2-§3).
   - Under `_visibility_guard` it re-checks the pin and re-filters by `_allowed` (`:883-891`).

## 2. How a publish travels today

1. `evidence.py:248-311` `_capture`:
   - Owner and root check (`:251-254`), then `ingest.capture_registered_file` (`:266-270`).
   - `workflow.prepare_capture` (`:291-295`) uses `config.render` (`evidence_config.py:86-95`), which writes `wiki.md` and `"dense.bin": b""` (`:95`). The unit id is `f"{id}-{revision}-{start_byte}"`. Routes are recorded by `_record_routes` (`:302`, body `:313-326`, `unit_ids[span.start_byte]` at `:323`).
   - `workflow.publish_capture` (`:304-307`), then the failure check (`:308-310`), then `ACCEPTED` (`:311`).
2. `Publisher._staged(root, generation)` (`publish.py:526-547`) puts each artifact in `projections/<generation key>/` with `lexical.sqlite` (`_LEXICAL`, `:34`) plus `_VIEWS = {"wiki.md","dense.bin"}` (`:35`).
3. `_manifest` (`:422-433`) records `lexical_hash` and the file hashes. The generation identity includes the `dense.bin` hash (`:645-647`). Older artifacts are carried into new manifests and keep their key, so their `projections/<key>/` folder stays valid.
4. Nothing in `src/` lists, deletes or renames files in `projections/<key>/`. A search for `iterdir|glob(|rmtree|unlink|scandir|listdir` in `publish.py` and for `projections` in `src/` found no such code. `_verified_and_intact` hashes only named files (`:440-450`), and `read_pinned` (`:927-951`) serves only named views. **So a separate file next to `lexical.sqlite` changes neither the snapshot, its hashes nor anything a search reads today.**

## 3. Parts to build on: fit as they are, or not

| Part | file:line | Verdict | Why |
|---|---|---|---|
| `scan_exact_dense` | `retrieval/exact_dense.py:193-247` | **Fits as is** | The query must be a `Sequence[float]` of length `dimension` (`:213-214`), so the caller passes a `list`, not an ndarray. Rows are `memoryview`s with format `f`, 1-d and contiguous (`_check_view`, `:36-47`). It is vectorized only when `read_batches` returns an exact `tuple`/`list` of length 1 (`:224-232`). Near-ties are re-scored exactly with `math.fsum` and ordered by id (`:150-172`), so the order is deterministic. Budget: about 254 B per row plus each backing buffer once (`:58-72`). One shared buffer of 16,384×1,536 B ≈ 25 MiB plus about 4 MiB of row overhead fits the 64 MiB default. |
| `fuse_ranked`, `RankedRow`, `RankedShard` | `retrieval/fusion.py:19-34, 97-124` | **Fits as is** | It groups by `evidence_unit_key` (`:57-62`) and scores with `fsum(1/(60+rank))` per family (`:118`). The order is (exact identifier first, −score, group key) (`:119-120`). It does **not** report which family found a group, so the caller keeps a set of lexical unit ids to label the channel. |
| `HybridRetriever` | `retrieval/hybrid.py:92-125` | **Does not fit** | It needs a `MaterializationResult` with its own pointer, a `ViewUnitMap`, a `ProfileSpec`, replicas and partition fetches. That is the canonical materialization, not the evidence publication. Using it would give the evidence service a second snapshot and break lead decision 2. Only its two building blocks (above) are reused. |
| `materialize_generation`, `read_dense_placement` | `retrieval/materialize.py:215-227, 90-114` | **Does not fit** | It has its own pointer swap, catalog verification and lease. Same reason. |
| `view_units.py` | `retrieval/view_units.py` | **Not needed** | The evidence unit is already the lexical unit (`lexical_units.unit_id`). |
| `ProfileSpec` / `DEFAULT_PROFILES["e5-small"]` | `runtime/profiles.py:79-113, 153-167` | **Fits as data** | It supplies the revision `614241f6…`, 384 dimensions, mean pooling, l2-normalized output, `query: `/`passage: `, max_length 512 and batch 16. |
| `ProfileRegistry.verify_and_load` | `runtime/profiles.py:316-359` | **Does not fit** | Its RAM check `required_ram <= host.ram_free_bytes` uses the ≈2.8 GiB combined estimate. The evidence host reports `ram_free_bytes=0` (`evidence.py:111-117`), so it would always refuse. |
| Lab pin path | `application/wiring.py:174-221` (`read_arm_pins`), `:87-112` (`resolve_arm_engine`), `:122-132` (`runtime_label`), `:135-150` (`_pin_record`) | **Fits as is** | It reads `<data_root>/qw2/pins/e5-small.json` (`_pin_path`, `:153-156`). It checks the license, the registry entry, pinning, the approved plan digest, file hashes (`registry._validate_files`, `:220`) and, by comparing the stored record with a freshly computed `_pin_record`, the installed transformers+torch versions (`:206-208`). So a torch upgrade turns the pin into `INTEGRITY_FAILED` until the owner re-runs the install. It returns a CPU `TransformersEngine(cpu_embedding=("mean",384))` (`:96-98`). The pin is written only by the existing consented lab install (job `_run_install`, `wiring.py:497-`; pin path and write `:527-528`, `blobs = self.registry.store`, whose root is the `--data-root` of `build_service`, `:674`, `:684`, called from `cli/main.py:38-45`). The evidence `service_root` is the same `--data-root` (`load_evidence_config`, `wiring.py:641-661`, passes `data_root.resolve()` as `requested`, `:646`; `provision` keys configs by `service_root`, `evidence_config.py:157-165`), so the pin lives at `<service_root>/qw2/pins/e5-small.json` (DESIGN §2.3). Cost: `_validate_files` (registry.py:79-91) calls `store.cached(file)` (store.py:222-229), which always hashes the blob (`digest`, store.py:211-220), so each `read_arm_pins` call reads and sha256-hashes all ≈470 MiB once (views are hard links, `install.py:259`, so the `samefile` branch skips a second hash) (§5). This wave never downloads. |
| `TransformersEngine` | `lab/engines/transformers_engine.py:25, 245-304, 427-464` | **Fits as is** | `local_files_only=True` and `trust_remote_code=False` (`:25`), safetensors with `weights_only` (`load`). `embed` re-normalizes in float64 and turns any runtime error into `LabError INTERNAL` (`:448-449`). It pads per batch (`:456`), so vectors depend on batch composition and the batch order must be fixed. `ModelProfile.context_tokens` defaults to 4096 (`contracts/lab.py:302`), so the adapter passes 512. `resolve_arm_engine` ignores `context_tokens` when comparing (`_ARM_PROFILE_FIELDS`, `wiring.py:63`). `load` runs its own RAM check against the real host (`:257-259`, `local_host`), not `_EvidenceHost`. There are no logging calls in `cognia/lab`. |
| `compiler/local_candidates.py:81-103` | — | **Pattern only** | It shows verify, then embed with `query_prefix`, then `scan_exact_dense`, then unload in `finally`. It uses `verify_and_load` (does not fit, above), so only the shape is copied. |
| `testing/fakes.py:144` | — | **Does not fit** | The fake engine returns `[[float(len(t))]]`, a 1-d vector. A new 384-d deterministic fake is needed. |
| `evidence_config` | `application/evidence_config.py:19-22, 53-95, 108-133, 136-147, 150-167` | **Needs change** | `_entry` (`:108-133`) rejects any key set other than `_FIELDS` (`:109`). `model_profiles=()` is hard-coded (`:61`). `render` is `:86-95`; `load` `:136-147`; `provision` `:150-167`. |
| CLI | `cli/evidence.py:43, 63, 132-182, 208-222` | **Needs change** | `--mode` choices are fixed. `_reindex` is the model for `kb embed`. |
| CKS contract | `contracts/cks/v1/search.request.schema.json:92-99`; `rev5_base.schema.json:801-807`; `search.result.schema.json:243-245`; `common.schema.json:1253-1321` | **Fits as is** | Mode `hybrid` and channel `dense` already exist, as does the optional `coverage.routing` (OpaqueId). `DoctorCheck.check` already lists `model_profile` (`:1298`), and `DependencyStatus.detail_code` is an OpaqueId. **No contract change.** |

### 3.1 Exact call sequence that yields `ModelProfile` and `InstalledArtifact` for `resolve_arm_engine`

`read_arm_pins` returns only the pin record (`wiring.py:221`), and `_arm_profile` (`:70-84`) is private. So `open_embedder` (L3) uses only public names, in this order (wiring and the engine are imported lazily inside the function):

```python
from cognia.application import wiring                                  # lazy
from cognia.lab.artifacts.registry import SQLiteArtifactRegistry       # registry.py:29-35
from cognia.lab.artifacts.store import BlobStore                       # as wiring.py:45
from cognia.contracts.lab import ModelProfile                          # contracts/lab.py:295-302
root = data_root.absolute()                                            # same root rule as wiring.py:175
record = wiring.read_arm_pins(root, settings.profile_id)               # :174-221; verifies pin, plan, file hashes, runtime
artifact = SQLiteArtifactRegistry(BlobStore(root)).get(record["artifact_id"])   # registry.py:113 -> InstalledArtifact
profile = ModelProfile(profile_id=settings.profile_id, artifact_id=artifact.artifact_id,
                       engine="transformers", task="embedding", context_tokens=512)
engine = wiring.resolve_arm_engine(profile, artifact, data_root=root, device="cpu")  # :87-98
model = engine.load(profile, artifact)                                 # transformers_engine.py:245
vectors = engine.embed(model, texts) ... engine.unload(model)          # :427, :466 (unload in finally)
```

Why it passes `resolve_arm_engine`: `artifact.pinned` was already checked by `read_arm_pins` (`:203-204`). The comparison at `:91-95` dumps both profiles without `_ARM_PROFILE_FIELDS = {"context_tokens","params","gpu_layers"}` (`:63`); `_arm_profile` for an e5 repo builds `ModelProfile(profile_id, artifact_id, engine="transformers", task="embedding")` (`:73-75`) with `entry_file=None` and `quantization=None` (defaults, `contracts/lab.py:299-300`), which are exactly the fields set above. `context_tokens=512` is excluded from the compare, so it is free to set (the default 4096, `:302`, would be wrong for e5). `task == "embedding"` and `device == "cpu"` then return `TransformersEngine(data_root, cpu_embedding=("mean", 384))` (`:96-98`). The registry is read a second time (once inside `read_arm_pins`); this is one SQLite read and keeps `wiring.py` unchanged. L3 pins this sequence with `test_open_embedder_call_sequence` (PLAN L3), which records every call through monkeypatched `wiring.read_arm_pins`, `SQLiteArtifactRegistry` and `wiring.resolve_arm_engine`.

## 4. Gaps between the libraries and the installed service

| # | Gap | Where it shows | Closed by |
|---|---|---|---|
| G1 | The config cannot say "semantic on" | `evidence_config.py:109` rejects extra keys | L5a |
| G2 | `_search` rejects `hybrid` | `evidence.py:329-330` | L5b |
| G3 | No place to store vectors per source version and profile; `dense.bin` is empty and is part of the generation id | `evidence_config.py:95`, `publish.py:645-647` | L2 (store), L4 (sidecar path) |
| G4 | No pinned read of vectors with authorization; `search_pinned` reads only lexical | `publish.py:856-891` | L4 |
| G5 | No way to give earlier sources vectors without re-capture | only `legacy_sources`/`kb reindex` exist (`publish.py:893-921`, `cli/evidence.py:132-182`) | L4 + L5b + L6 |
| G6 | No safe service-side model opener: `verify_and_load` fails on the evidence host and the lab path needs wiring | §3 | L3 |
| G7 | No channel-aware fusion or cut-off for evidence hits | `fusion.py` has no channel | L1 |
| G8 | No 384-d deterministic fake | `testing/fakes.py:144` | L3 |
| G9 | Doctor always says `model: MISSING` | `_doctor` `evidence.py:519-538`, model row `:534-535` (also reached by `capabilities`, `:473-475`) | L5b (only when semantic is configured) |
| G10 | `LocalConfig` Protocol (`evidence.py:53-65`) and the test `ServiceConfiguration` (`tests/application/test_evidence.py:65-114`) have no `semantic` attribute | — | L5b reads `getattr(config, "semantic", None)`. The Protocol stays as is, so no existing test changes. |
| G11 | The CLI has no meaning mode and no embed command | `cli/evidence.py:43` | L6 |
| G12 | The lexical pin closes before any second read | `evidence.py:352-353` | L5b's new `_search_hybrid` runs the lexical and semantic reads inside one `with publisher.pin(...)`; `_search_hits` is not changed |
| G13 | A backfill holds one pin far longer than `_PIN_TTL` (1 min, `publish.py:36`): embedding is 3–20 s per 1,000 lines and 6–35 min per 100,000 (§5); `legacy_sources` renews only per artifact (`:912-917`), and one large artifact can embed for minutes | `publish.py:833, 841, 884` (expiry checks) | L4 + L5b: embed with no pin held, then re-pin and re-check before each write (DESIGN §6.2) |

## 5. Cost figures

**Measured in this repository.** Source: `_pkg/plan/wave-1227/evidence/D8A-BENCH.txt` (tip `2d6b22e`, busy host, numpy 2.5.5, dimension 384) and `docs/DECISIONS.md:178` (D8).

| What | Figure |
|---|---|
| `scan_exact_dense`, 200 rows | 2.8 ms |
| 1,000 rows | 9.5 ms |
| 3,000 rows | 33.8 ms (D8: "3,000 rows in 34 ms") |
| Hybrid at 5,000 units, cold / warm / new query | 124 ms / 4.9 ms / 125 ms; scan is 74% of the profile |

**Derived. Marked as such and measured by the plan (PLAN §Measurements).**

| What | 1,000 lines | 100,000 lines | Basis |
|---|---|---|---|
| Scan per query | ≈10 ms (measured) | ≈1.1 s (**extrapolated** linearly from 11 µs per row at 3,000) | the sidecar reader passes batches of ≤16,384 rows (this wave's read size); the library flushes internally every 1,024 rows (`exact_dense.py` `_CHUNK_ROWS`) |
| Reading vectors from SQLite per query | ≈5 ms | ≈0.2–0.5 s (**assumed**) | 100k BLOB rows from N sidecar files |
| Opening sidecars | per artifact ≈1 ms (**assumed**) | 1,000 sources ≈1 s | one `_connect` per visible artifact |
| Disk | ≈1.6 MB | ≈165 MB | **computed**: 384×4 = 1,536 B vector + unit id ≈50 B + SQLite page overhead ≈5% |
| Embedding (backfill) | 3–20 s | 6–35 min | **ASSUMED** 50–300 lines per second for e5-small on CPU with batch 16. Measured by the live test (L3). |
| Model load | 1–3 s (**assumed**) | same | weights ≈470 MB on disk (safetensors), RAM 0.5–1 GB (**assumed**) |
| Query embedding | ≈20–60 ms (**assumed**) | same | one text, at most 512 tokens |
| Pin verification (`read_arm_pins`) | ≈0.34 s sha256 of ≈470 MiB (**measured by the lead, in memory**) + one read of the files (cold or OS-cached, **not measured**, PLAN M6) | same | once per `hybrid` CLI call, per `kb embed`/capture-hook run, per `doctor` with semantic on; never for exact/lexical/context/trace; not cached (DESIGN §4) |

Conclusion: at 1,000 lines a meaning search costs about model load plus pin verification (≈0.34 s + read) plus 50 ms. At 100,000 lines about 2–3 s per CLI call goes to scanning and reading, plus pin verification and the load. That is acceptable for the first CLI slice and inside the 30 s CLI deadline. A long-lived service (MCP or web) would keep the model loaded; that is a later wave.

## 6. Coordination facts

**Merge state at `dev` `a584734`, read from the tree (not from git, which was denied):**

| Lane | Merged? | Evidence in the base tree |
|---|---|---|
| earlier REINDEX | **merged** | `legacy_paths` (`evidence.py:183-210`), `legacy_differs` (`:377`), `Publisher.legacy_sources` (`publish.py:893-921`) |
| 1234 RHAND | **merged** | `_search_hits` (`evidence.py:342-384`), `_pack`/`context` (`:439-471`), `_read` (`:427-437`), `_locate` (`:394-418`), `_capabilities` (`:473-475`), `deadline_ms` (`:137-140`) |
| 1234 MCPRO | **merged** | (MCP surface; touches none of this wave's files) |
| 1234 RCLI | not merged | `cli/evidence.py` still has `--mode` choices `("exact","fts")` only (`:43`) |
| 1238 RANK | **merged** | `QueryPlan`/`plan_query`/`unit_facts` (`retrieval/lexical.py:113-138`), `full_facts`…`facts_for` (`:300-349`) |
| 1238 ORDER | not merged | no `rank=` parameter on `search_pinned` and no `PinnedLookup.partial` (`search_pinned` signature `publish.py:856`; `PinnedLookup` fields `:86-91` are hits, missing, stale, legacy, searched) |
| 1237 CAPTRUTH, ORIGIN, STARTMSG, REMOVE | not merged | no `unpublish_source` in `publish.py`; no `UNCONFIGURED` start message in `evidence_config.py` |

| Shared file | Changed by waiting (unmerged) waves | Order this wave assumes |
|---|---|---|
| `application/evidence.py`, `storage/publish.py` | 1238 ORDER; 1237 L3 CAPTRUTH, L4 ORIGIN, L6 REMOVE (adds `unpublish_source`); wave-1240 lanes | ORDER → CAPTRUTH → ORIGIN → REMOVE → **L4** → **L5b**; wave-1240 L1–L7 before REMOVE as its PLAN line 25 orders them; wave-1240 L8 and this wave: first ready merges, other rebases. If a predecessor other than ORDER slips, this wave waits for ORDER only and the late lane rebases (PLAN §2) |
| `retrieval/lexical.py` | 1238 RANK (merged) | **not touched** by this wave; L5b consumes the lexical order that ORDER produces |
| `application/evidence_config.py` | 1237 STARTMSG | STARTMSG → **L5a** |
| `cli/evidence.py` | 1234 RCLI; 1237 STARTMSG, REMOVE | RCLI → STARTMSG → REMOVE → **L6** |
| `tests/cli/test_evidence.py` | 1237 STARTMSG | **not touched** (L6 adds its own file) |

wave-1237 L6 REMOVE adds `Publisher.unpublish_source`. A removed source leaves the manifest, so its sidecar is never read again; the file stays on disk like its `lexical.sqlite` does. No interaction beyond the merge order.

## 7. Open facts this analysis could not settle (measured in the plan)

1. Real e5-small throughput and RAM on the dev host (live test, L3).
2. The cosine gap between paraphrase and nonsense pairs for e5-small, which sets the floor (live calibration, L3). The known e5 behaviour is that cosines bunch up between about 0.7 and 0.9, so 0.82 is an **assumed** starting value.
3. Whether torch gives bit-identical vectors across thread counts on one host. Not promised (REQUIREMENTS F17); the live test checks rank equality only.

## 8. Corrections made in this revision (review round 1)

The earlier draft cited `evidence.py` as it stood **before** wave-1234 RHAND merged (e.g. `_search` at 309-359, `LEXICAL_ONLY` at 315, doctor at 447-448). RHAND is already on `dev`: `_search` is `:328-340`, the shared `_search_hits` `:342-384`, `_pack` `:439-471`, `_doctor` `:519-538`. Every `evidence.py` and `evidence_config.py` cite in the four files was re-read at `d673f5c` and corrected; RHAND was removed from every dependency and merge order (§6). The review findings were all confirmed against the source; none was rejected.

## 9. Corrections made in this revision (review round 2)

All five findings were checked against the source and accepted; none was rejected.

1. **Single-word lexical assumption (−4).** Confirmed: `_compile` ANDs one clause per part (`lexical.py:105-110`), so `Where do the receipts go?` is not a full hit on line 2; under ORDER it would be a partial hit whose presence rests on the weight formula. DESIGN §9, PLAN L5b (`test_literal_hits_keep_citations_in_hybrid`, the truncation test, the hand walks) and REQUIREMENTS F9/F11 now use one-word queries (`receipts`, `회의`, `meeting`, `ledger`) or queries whose parts occur in no line (df 0 → no partial), and every hand walk was redone on the clause rules (`:72-102`) and ORDER's tiers.
2. **FakeEmbedder fallback (−2).** Confirmed: 8 buckets × 48 dims overlapped the concept dims. DESIGN §8 now reserves dims 0–7 for concepts/overrides and puts the fallback one-hot at 8–383, so fallback-vs-concept cosine is exactly 0; collisions between two fallback texts are handled by never relying on them (stores in no-hit tests have a concept dim on every line, asserted in setup); new L3 test `test_fake_fallback_is_orthogonal_to_concepts`.
3. **Per-call pin verification cost (−2).** Confirmed, with one detail added: the hash is paid even though views are hard links, because `store.cached` (store.py:222-229) always runs `digest` on the blob. Cost stated in DESIGN §4, §5 above, REQUIREMENTS F19/N5; doctor neither skips nor caches (DESIGN §7); cold read is PLAN M6.
4. **Open check on the install root (−1).** Settled in DESIGN §2.3 with cites (install `wiring.py:527-528`, `:153-156`, `:674`, `:684`; evidence `:641-661`, `evidence_config.py:157-165`); the L3 check task and the `semantic_model_root` option were removed. The round-1 cites `wiring.py:519-544` and `:643,652` in §3 were off and are fixed.
5. **Stub dependencies and unmerged predecessors (−1).** PLAN §1/§2: L2/L3 merge only after L1 (stubs never reach `dev`); cross-wave order on `evidence.py`/`publish.py` per the lead, wave-1240 placed per its PLAN line 25, and a fallback (wait for ORDER only, late lanes rebase).

Also fixed: the base commit (`.git/refs/heads/dev` = `a584734`, RANK merged) and the `lookup` cite (`lexical.py:263-291`, was `:228-256`).

## 10. Benchmark on the open practice set (2026-12-23, `_pkg/tools/semantic_bench.py`)

Set: 48 invented documents, 2,434 lines, 72 questions with 97 expected places, made for tuning (`{{PRACTICE_HOST}}/workspace/kb-practice/set`). Tuned on topics P01-P04, looked at once on P05-P06. Word hits come from the shipped `kb search`; joining was simulated with the rules of DESIGN section 5. Slots follow the rules of the set (10 slots of 5 lines, each hit widened by 2 lines). e5-small on the CPU. Figures are missed places out of 97, lower is better.

| Unit and cut-off | Question alone | Up to 5 search terms + question, each joined | Vectors | Build at 100 % CPU load |
|---|---|---|---|---|
| words only | 37 | 15 | 0 | - |
| one line, 0.82 (first design) | 24 | **22, worse than words only** | 2,434 | 39 s |
| **one line with its two neighbours, 0.82 (chosen)** | **21** | **12** | 2,434 | 105 s |
| two neighbours on each side, 0.82 | 18 | 11 | 2,434 | not kept |
| 5 lines, every 2nd line, 0.82 | 17 | 13 | 1,229 | 58 s |
| 5 lines, every 3rd line, 0.82 | 19 | 15 | 826 | 38 s |
| 5 lines without overlap, 0.82 | 23 | 15 | 507 | 26 s |
| blocks of 300 characters, 0.82 | 26 | 30 | 467 | - |

The chosen row and the first two rows match hits by the same line. The other rows let a piece support any word hit inside it, which gives the chosen unit 20 and 10.

What follows:
1. Short search terms with one-line vectors bring in noise. Without a cut-off they are much worse for every unit (21 to 89 missed), so the cut-off stays at 0.82: 0.84 loses more for the question alone.
2. A cut-off cannot tell "no answer": best cosine for questions without an answer 0.826-0.898, with an answer 0.813-0.952. Nearly every question without an answer still gets hits. Documents must not promise otherwise.
3. Half weight for the meaning channel was never clearly better. Equal weight stays.
4. Paraphrase questions gain least when search terms are given (8 missed with words only, 9 with the chosen unit). The gain is in questions typed as a sentence.
5. A limit of 400 or 600 characters for the neighbours changed nothing here (longest line 149 bytes); it protects the middle line in files with long lines.

Limits: small numbers, so differences of about 5 places may be chance; blank lines and headings do not occur in this set; speeds were taken under full load and must be repeated. Not measured: KURE-v3 (run only when the GPU is free), e5-base (not downloaded).
