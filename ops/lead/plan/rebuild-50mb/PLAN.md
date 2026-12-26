# 50 MB Rebuild Measurement — Requirements, Analysis, Design and Plan

Base: `{{REPOSITORY}}` `dev` `e44bb06` (read-only analysis; no product code or tool change). Scope: measurement only (`ops/lead/plan/TRACKER.md`, `archive/TRACKER-2026-12.md` "After 1240"). Invented data only.

## 1. Requirements — What "full rebuild" means at `e44bb06`

| Candidate | Command / call path (`file:line`) | What it re-does | Applies to a corpus built today? |
|---|---|---|---|
| **File-by-file first add** | `cognia kb ingest --root-id ... --relative-path ... --idempotency-key ...` (`cli/evidence.py:45-53, 419-448` -> `application/evidence.py:553-634` -> `ingest.py:114-184, 345-417` -> `publish.py:1058-1284`); harness: `kb_scale.py:303-336` (`prepare`) | Captures raw bytes (`capture.sqlite`), parses lines (`evidence_config.py:78-101`), writes receipts & `evidence_trace_route`, stages `projections/<gen>/{lexical.sqlite, wiki.md, dense.bin}`, verifies `_inventory`, updates `lexical-catalogue.sqlite`, swaps `evidence_pointer` with full `carried` manifest | Yes, on a fresh root. Re-adding unchanged files returns `published` without restaging (`publish.py:1098-1102`). |
| **Folder add** (`wave-1241` L4) | `cognia kb ingest --root-id documents` (`cli/evidence.py:344-389, 419-424` -> `application/evidence.py:305-345` -> `kb_folder.py:249-284` -> per-file `_capture`) | Enumerates import root, skips unchanged published hashes (`kb_folder.py:217-223`), runs full capture + publish per new/changed file (120 s deadline/file, `cli/evidence.py:21`) | Yes, on a fresh root with plain text files; on an unchanged existing root it scans and skips all files (`unchanged`). |
| **`kb reindex`** | `cognia kb reindex` (`cli/evidence.py:40-41, 241-290` -> `application/evidence.py:273-303` -> `publish.py:2077-2104` -> `capture` loop) | Scans `lexical.sqlite` for pre-Korean schema (`"grams" not in pragma_table_info('lexical_fts')`, `retrieval/lexical.py:222-230`) and re-captures only legacy sources | **No.** No-op on any corpus built post-`wave-1229` (`legacy_paths` returns `()`). |
| **Catalogue refill** | Internal `Publisher._catalogue` / `_fill_catalogue` (`publish.py:1182-1210` -> `catalogue.py:61-86, 118-129`) | Rebuilds `projections/lexical-catalogue.sqlite` from existing per-source `lexical.sqlite` files on the next publish after deletion/damage | Only after manual/fault removal + a new publish; no standalone CLI verb. |
| **`kb embed`** | `cognia kb embed` (`cli/evidence.py:42-44, 293-321` -> `application/evidence.py:347-425` -> `publish.py:2169-2258`) | Builds optional `e5-small` CPU vector sidecars (`semantic-<fp16>.sqlite`) per visible source | Only when `semantic_profile = "e5-small"` is configured and pinned; separate from lexical ingest. |
| **Stopped / non-rebuild** | `I2` shadow rebuild (`storage/reindex.py` absent, stopped in `docs/DECISIONS.md` 2026-12-23); `kb backup`/`restore`/`rebind` (`cli/product.py:66-74`) | `backup`/`restore` copy and hash-verify existing files; no index is rebuilt | Not applicable. |

**Most plausible reading:** A **fresh full ingest (building all derived lexical stores from scratch from ~50 MB of invented text)**. In `TRACKER-2026-12.md` ("After 1240") and `TRACKER.md`, the item follows `wave-1240` (`CARRY`, `INDEX`, `RANKIDX`), which changed `_carry` to metadata-only and added `lexical-catalogue.sqlite`, and skipped the 10,000-file run (`docs/MEASUREMENTS.md` §6). At that time `kb_scale.py` (file-by-file `kb ingest`) was the only bulk driver; `wave-1241` L4 later added folder add. `kb reindex` is a no-op on modern data, `kb embed` is optional semantic work, and `I2` is stopped.

## 2. Analysis — Scaling, Cost and Value

**Code-derived scaling (`F` files, `B` bytes, `U` lines/units; single-file cap `1,048,576` B in `ingest.py:55`, `kb_folder.py:29`):**
- **O(F) per-file constant:** Each file runs a full capture + publish cycle: `capture.sqlite` commit, `lease.sqlite3`, `BatchDispatcher` receipt, `projections/<gen>/` creation + `os.fsync`, `_inventory`, `_swap` (`PRAGMA synchronous=FULL`). Measured on 60-line files: 1.0–1.7 s/file (`docs/MEASUREMENTS.md` 2.1).
- **O(F²) manifest disk & JSON work:** `evidence_generation` stores the full `carried` dict every publish (`publish.py:1177, 1269`; ~0.4–0.5 KB/entry, `wave-1240/ANALYSIS.md` §4). At `F = 1,000`, `documents/` is 429 MB and `service/` 110 MB for 4.0 MB of text. `LEDGER` (`wave-1240` L9) is unbuilt.
- **O(B) + O(U) content work:** Line split (`evidence_config.py:78`), `evidence_trace_route` inserts (`evidence.py:623-634`), 4-col FTS5 `lexical.sqlite` stage + `_inventory` verify (`lexical.py:232`, `publish.py:617`), and `catalogue.add` (`catalogue.py:61-86`). Disk per byte of text (excluding `O(F²)` manifests): ~6–10× `B` (INFERENCE: raw + `wiki.md` + two 4-col FTS5 DBs + trace routes).

| Candidate measurement | Est. host time (INFERENCE) | Est. disk (INFERENCE) | Shared-host risk | Decision / user promise served | Recommendation |
|---|---|---|---|---|---|
| **A. 50 MB in ~13,000 × 3.85 KB files** | 3.6–6+ h (worse as manifest grows) | **~42–45 GB** (`13000²/2 × 0.5 KB` manifests) | High (disk, I/O, long CPU/lock) | None; `O(F²)` manifest limit is already known (`wave-1240/ANALYSIS.md` §4) | **Do not run** (too low return) |
| **B. 50 MB in 100 × 8,000-line (~512 KB) files** (`kb_scale.py prepare`) | **10–25 min** (~6–15 s/file; well under 120 s/file deadline) | **~0.6–1.0 GB** (`O(F²)` manifest ~2.5 MB) | Low (short, bounded, isolated root) | Directly satisfies the 50 MB item; exercises `O(U)/O(B)` FTS5 + catalogue + route scaling untested by 4 MB corpus | **Recommended** |
| **C. Folder add of 1,000 × 60-line files (4.0 MB)** on copy of kept `.md` files | 18–30 min (at 1.0–1.7 s/file) + ~5 s unchanged rerun | ~540 MB (same as kept corpus) | Moderate (up to 30 min) | Closes `docs/MEASUREMENTS.md` §8 "Folder add of 1,000 files: limit 30 min"; does not test 50 MB | **Optional separate run** (see Q2) |
| **D. `kb reindex` / `kb embed` at 50 MB** | `reindex`: <5 s (0 files); `embed`: ~9 h CPU (`105 s / 2,434 lines` × 800k) | `embed`: ~1.3 GB vectors | High for `embed` | None for this item (`reindex` no-op; `embed` out of scope) | **Do not run** |

**Plain verdict:** Running 50 MB as 13,000 tiny files has **too low a return to run** — it spends 4–6 hours and ~42 GB proving an already-known `O(F²)` manifest slope. **Candidate B (50 MB in 100 × 8,000-line files, ~51.2 MB text, 800,000 units)** delivers the real 50 MB rebuild measurement using the existing `kb_scale.py prepare` harness with zero new scripts, ~10–25 min wall time, and <1 GB disk. (INFERENCE: per-file time at 8,000 lines is ~5–15 s based on 2.66 s per 5,000 FTS5 rows in `MEASUREMENTS.md` 1.2 plus `_inventory`, `catalogue.add` and `_record_routes`.)

## 3. Design of the Recommended Measurement (Candidate B)

- **Harness & data root:** Use `ops/lead/tools/bench/kb_scale.py prepare` (no new script). Each generated file has `8,000 × 64 + 8 = 512,008` B (Windows CRLF, well below `1,048,576` B cap); 100 files = **51.20 MB** text (800,100 lines). Data lives in a brand-new folder `"$LOCALAPPDATA/cognia-search-run/rebuild-50mb-<YYYYMMDD>"` (`scoped_root`, `kb_scale.py:224-233`), never inside the repo. The kept 1,000-file corpus is never touched.
- **Pass/fail & stop conditions:** Report-only for total time (no product SLO for 50 MB rebuild; each file must finish within the 120 s CLI capture deadline `_INTERACTIVE_CAPTURE_MS`). **Stop immediately if:** (1) free disk on `$LOCALAPPDATA` drive < 10 GiB before or during run, (2) wall time > 45 min, (3) any `kb ingest` fails/times out, or (4) another project holds the shared heavy-run lock or host load prevents fair timing (check `tools/suite_gap.sh` / host CPU first).
- **Exact Windows Git Bash commands:**
```bash
set -euo pipefail
REPO="{{REPOSITORY}}"
PY="$REPO/.venv/Scripts/python.exe"
BENCH="{{PACKAGE}}/tools/bench/kb_scale.py"
BASE="$(cygpath -u "$LOCALAPPDATA")/cognia-search-run"
RUN_ROOT="$BASE/rebuild-50mb-$(date -u +%Y%m%d)"
LOG="{{PACKAGE}}/plan/results/rebuild-50mb-e44bb06.log"
# 1. Pre-check (commit, clean tree, disk >= 10 GiB, host CPU busy %, parent exists, new root absent)
mkdir -p "$BASE" "{{PACKAGE}}/plan/results"
date -u +%Y-%m-%dT%H:%M:%SZ | tee "$LOG"
git -C "$REPO" rev-parse HEAD | tee -a "$LOG"
test -z "$(git -C "$REPO" status --short)"
df -k "$BASE" | tee -a "$LOG"
powershell.exe -NoProfile -Command "(Get-CimInstance Win32_Processor).LoadPercentage" | tee -a "$LOG"
test ! -e "$RUN_ROOT"
# 2. Timed 50 MB full rebuild (wall + user/sys CPU via bash `time`; JSONL progress & totals via stdout)
(time PYTHONPATH="$REPO/src" "$PY" "$BENCH" prepare --root "$(cygpath -w "$RUN_ROOT")" --files 100 --lines 8000 --seed 7) \
  > "{{PACKAGE}}/plan/results/rebuild-50mb-e44bb06.jsonl" 2>> "$LOG"
# 3. Post-check (end time, file/byte counts, disk before/after, host busy %, clean tree)
date -u +%Y-%m-%dT%H:%M:%SZ | tee -a "$LOG"
find "$RUN_ROOT/documents" -maxdepth 1 -name 'f*.md' | wc -l | tee -a "$LOG"
du -sb "$RUN_ROOT/documents"/f*.md | awk '{s+=$1} END {print "raw_bytes=" s}' | tee -a "$LOG"
du -sb "$RUN_ROOT/service" "$RUN_ROOT/documents" "$RUN_ROOT" | tee -a "$LOG"
df -k "$BASE" | tee -a "$LOG"
powershell.exe -NoProfile -Command "(Get-CimInstance Win32_Processor).LoadPercentage" | tee -a "$LOG"
test -z "$(git -C "$REPO" status --short)"
# 4. Cleanup by verified absolute path (only after log & JSONL are checked)
case "$RUN_ROOT" in */cognia-search-run/rebuild-50mb-[0-9]*) rm -rf -- "$RUN_ROOT" ;; *) echo "REFUSED_CLEANUP"; exit 1 ;; esac
```
- **Recorded fields:** UTC start/end (`date -u`), wall (`real`) and CPU (`user+sys`), file count (100), line count (800,100), raw text bytes (~51.20 MB), `service_bytes` & `publication_bytes` (from `kb_scale.py` `prepared` JSON), `du -sb` of `service`/`documents`/total, `df -k` before/after, CPU `LoadPercentage` before/after, `HEAD` commit (`e44bb06`), clean-tree confirmation.
- **Entry in `docs/MEASUREMENTS.md`:** Add **`### 2.5 Full rebuild of 50 MB invented text`** under `## 2. Search and ingest speed` (keep `2.1` and `8` intact):
  - Wording frame: `Setting: <YYYY-MM-DD> <HH:MM>–<HH:MM> UTC, dev <SHA> (clean), kb_scale.py prepare --files 100 --lines 8000 --seed 7, 100 invented files, 800,100 lines, <RAW_MB> MB raw text, host CPU <BEFORE>% -> <AFTER>%. Result: wall <REAL> s (<PER_FILE> s/file), CPU <CPU> s, disk <TOTAL_MB> MB (service <SVC_MB> MB, documents <DOC_MB> MB, publication_bytes <PUB_MB> MB); 4 post-build verification queries OK. Decision: closes the post-1240 50 MB rebuild measurement; 13,000 × 3.85 KB run skipped (O(F²) manifest disk ~42 GB, 4–6 h).`

## 4. Ordered Steps, Parallelism, Cost and NOT_RUN

| Step | Action | Depends on | Parallel with | Est. time / quota |
|---|---|---|---|---|
| 1 | Owner approval of Q1–Q3 (or apply recommended option per standing rule) | This plan | — | 0 min / 0 asks |
| 2 | Pre-checks (`dev` clean at `e44bb06`, free disk ≥ 10 GiB, no heavy host lock) | Step 1 | — | 1 min / 0 asks |
| 3 | Run `kb_scale.py prepare --files 100 --lines 8000 --seed 7` + post-checks | Step 2 | None (exclusive host I/O) | 10–25 min / 0 asks |
| 4 | Verify JSONL + log, then clean up `$RUN_ROOT` by guarded absolute path | Step 3 | — | 1 min / 0 asks |
| 5 | Record `### 2.5` in `docs/MEASUREMENTS.md` and update `TRACKER.md` in the next docs lane (1 reviewer, no full suite per `DECISIONS.md` 2026-12-25) | Step 4 | Unrelated code/bench work | 10 min / 1 docs review ask |

**NOT_RUN (by design):** 50 MB in 13,000 × 3.85 KB files (low return, ~42 GB / 4–6 h); `kb reindex` (no-op on modern sources); `kb embed` at 50 MB (~9 h CPU); 1,000-file folder add (`wave-1241` L4 30-min gate — separate unless Q2 selects it); pyright and live tests.

## 5. Open Questions for the Owner

1. **Q1 (50 MB shape):** Run Candidate B (**100 × 8,000-line files, ~51.2 MB**, ~10–25 min, <1 GB disk) and close the "50 MB rebuild" item, skipping the 13,000-file run? **Recommendation:** Yes — measures real 50 MB `O(U)/O(B)` ingest/FTS5/catalogue cost without wasting 4–6 h and ~42 GB on the already-known `O(F²)` manifest slope.
2. **Q2 (1,000-file folder-add 30-min gate in `MEASUREMENTS.md` §8):** Also run a separate 1,000-file `cognia kb ingest --root-id documents` check on a copy of the kept corpus's `.md` files (4.0 MB, ~18–30 min, ~540 MB disk) to close §8's unmeasured 30-min limit, or leave it deferred? **Recommendation:** Defer for now (close only the 50 MB item first; run folder-add later if bulk small-file ingest becomes a user priority).
3. **Q3 (`LEDGER` manifest growth):** Given that `O(F²)` manifest growth in `evidence_generation` makes >5,000 small files expensive on disk, keep `wave-1240` L9 `LEDGER` gated/deferred until a real multi-thousand-file need arises? **Recommendation:** Yes — no current user workload requires >1,000 files.

## 6. Score, pilot and lead decision (lead, 2026-12-26 10:15)

- READ Score of sections 1 to 5 by cx: 68/100, changes (`briefs/rebuild-plan-score.cx.effort.out.md`). Main points: the estimates of section 2 (10 to 25 min, below 1 GB) had no measured basis; ingest writes one durable receipt file per line, so candidate B makes about 800,000 files; several `file:line` citations of section 1 are stale; the command block did not bound time or disk. Sections 1 to 5 are therefore not a plan to run.
- MEASURED Receipt files in the kept 1,000-file fixture: 62,000 files under `service/evidence-receipts` for 1,000 files of 60 lines (file walk by the lead, 10:10).
- MEASURED Pilot on `dev` `e44bb06` (clean), `kb_scale.py prepare --files 2 --lines L --seed 7`, one run each, wall time of the whole process, host busy (CPU 77 % at the start, another project's work running), records `plan/results/rebuild-50mb/pilot.log`, `pilot-2x60.jsonl`, `pilot-2x8000.jsonl`:

| Shape | Text | Wall | Receipt files | Service folder | Publication |
|---|---|---|---|---|---|
| 2 files of 60 lines | 7.7 KB | 4.6 s | 124 | 0.38 MB | 0.66 MB |
| 2 files of 8,000 lines | 1.02 MB | 224.3 s | 16,004 | 5.1 MB | 28.0 MB |

- INFERRED marginal wall time for the tested layouts is (224.3 - 4.6) s / 15,880 more lines = 13.8 ms per line. Both layouts held file count at two. The file walk of the kept 1,000-file fixture measured receipt count only.
- INFERRED projection for about 50 MB (800,000 lines) from the two-file pilot is about 3.1 hours of wall time on a busy host (800,000 x 13.8 ms = 11,040 s), about 800,000 receipt files and about 1.7 GB of logical bytes for service and publication combined in candidate B (33.1 MB per 1.02 MB of text). The harness sums logical file lengths. Allocated disk size was not measured. The harness calls the CLI entry point with `kb ingest` in process, using the same capture-request path with a 120 s deadline. Both in-process captures of 8,000 body lines each succeeded. Individual captures were untimed. The 112 s figure is half the wall time of the whole `prepare` run and gives no evidence of deadline headroom. NOT_RUN applies to deadline behavior for a standalone large-file ingest, CPU timing, an idle-host run, and repeats.
- Lead decision (owner may overrule). The lead closed the item because the added evidence from the full 50 MB run did not justify about three hours of shared host time. The pilot and the projection are recorded in `docs/MEASUREMENTS.md`, the per-line receipt cost and the deadline risk for large files go to `docs/BACKLOG.md` as a product row, and the tracker item closes with that record. Q2 and Q3 of section 5 stay deferred as recommended there.
- Cleanup: both pilot folders below the local `cognia-search-run` folder were deleted after the records were read (10:15); the kept fixture `search-speed-1000` was not touched.
