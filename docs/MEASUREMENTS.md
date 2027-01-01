# Cognia measurements

Every measured result and the decision it drove, so that nobody pays for the same run twice. Decisions are in `docs/DECISIONS.md`, state in `docs/HANDOFF.md`, rules in `docs/WORKING-INSTRUCTIONS.md`.

- Data: invented text or public benchmarks only. No real knowledge-base text, answer keys or private records.
- Sources: `wave-N/...`, `results/...` and `TRACKER.md` are under `ops/lead/plan/`, scripts under `ops/lead/tools/`. A source that is not there is in the checked archive on the lead's PC (`_pkg/archive/`); the figure here is then the record.
- Add a row on the day of the measurement: setting, commit, host load, result, decision. Never overwrite an old figure; say what replaced it.

Sources: `docs/...` and the files in `ops/lead/plan/` are in Git. These historical sources are outside the clone: `kb-fit/PLAN.md`, `PLAN_DETAILED.md`, `PACKET.md`, `HOST-*`, `private/...` and the merge receipts; the tracker repeats their main figures.

## 1. Search quality

### 1.1 Meaning search on the open practice set (`near3-v1` selection)
- Setting: 48 invented docs, 2,434 lines, 72 questions, 97 expected places. Tuned on P01–P04, checked once on P05–P06. Model: `intfloat/multilingual-e5-small` @ `614241f622f53c4eeff9890bdc4f31cfecc418b3`, CPU, RRF `k=60`, equal weights, floor `0.82`. Host at 100% CPU during build timings.
- Scoring: missed places out of 97 (lower is better). `line-v1`, `near3-v1`, and words-only match hits by the same line; multi-line piece rows allow a piece to support any word hit inside it (`near3-v1` would score 20 / 10 under that rule).

| Question / unit | Setting | Missed (q alone / terms+q) | Vectors / build time | Decision | Source |
|---|---|---|---|---|---|
| Words only | `kb search`, lexical | 37 / 15 | 0 / — | Baseline | `wave-1239/ANALYSIS.md` §10 |
| One line (`line-v1`) | floor 0.82 | 24 / **22** | 2,434 / 39 s | Rejected (worse than words only with terms) | `wave-1239/ANALYSIS.md` §10 |
| **Line + 1 neighbour each side (`near3-v1`)** | floor 0.82, max 600 chars | **21 / 12** | 2,434 / 105 s | **Chosen** (`docs/DECISIONS.md`, "Search by meaning") | `wave-1239/ANALYSIS.md` §10 |
| Line + 2 neighbours each side | floor 0.82 | 18 / 11 | 2,434 / not kept | Deferred (higher build cost) | `wave-1239/ANALYSIS.md` §10 |
| 5 lines, every 2nd line | floor 0.82 | 17 / 13 | 1,229 / 58 s | Next option if build is too slow | `wave-1239/ANALYSIS.md` §10 |
| 5 lines, every 3rd line | floor 0.82 | 19 / 15 | 826 / 38 s | Not chosen | `wave-1239/ANALYSIS.md` §10 |
| 5 lines, no overlap | floor 0.82 | 23 / 15 | 507 / 26 s | Not chosen | `wave-1239/ANALYSIS.md` §10 |
| Blocks of 300 chars | floor 0.82 | 26 / 30 | 467 / — | Rejected (noise with terms) | `wave-1239/ANALYSIS.md` §10 |

Key observations (`wave-1239/ANALYSIS.md` §10):
- Without a cosine floor: 21 to 89 missed across units (far worse). Floor `0.84` lost more on question-alone than `0.82`.
- No-answer detection: best cosine for no-answer was `0.826–0.898` vs answerable `0.813–0.952`. A floor cannot detect "no answer".
- Fusion weight: half weight for meaning was never clearly better than equal weight (`1.0`).
- Paraphrase with search terms: words only 8 missed, `near3-v1` 9 missed; gain is mainly on sentence questions.
- Neighbour cap `400` vs `600` chars: identical on this set (longest line 149 bytes); `600` kept to protect long lines.
- Note: in this table fusion was simulated over shipped `kb search` word hits. The table below repeats the question-alone case on built code.

Built product, `dev` `9707b6a`, `ops/lead/tools/meaning_run.py`, question alone, all 72 questions, 97 expected places. Run twice on 2026-12-23 beside other work; both runs gave the same hits, byte for byte.

| Group (places) | Words only, missed | By meaning, missed |
|---|---|---|
| **All (97)** | 36 (simulated 37) | **22** (simulated 21) |
| Korean (80) | 29 | 18 |
| English (17) | 7 | 4 |
| Korean paraphrase (22) | 20 | 16 |

- Questions without an answer: both searches show hits for all 12, so a hit is not proof that an answer exists.
- Times on a busy PC, not comparable with idle figures: embedding 48 documents 120 s; one question, median, 0.5 s by words and 5.8 s by meaning (each command loads the model again).

### 1.2 Other quality and parity checks
| Question | Setting (data, host, commit) | Result | Decision | Source |
|---|---|---|---|---|
| C2 lexical search comparison (existing lexical baseline vs Cognia) | Synthetic corpus on `dev` `337dc6d`; reported breakdown covers 100 questions | Missed: 28 -> 23 of 185; 7 better, 4 worse, 89 equal; `p = 0.55` | Lexical gate met. Keep the existing baseline. The meaning-search run is report-only. | [December tracker archive, C2 row](../ops/lead/plan/archive/TRACKER-2026-12.md#packages) |
| Citation reader (`wave-1236`) | `dev` `06add1c`, plus an independent randomized check | 21 strings: 0 wrong; 60,000 random texts: 0 diffs | Accepted, pushed `06add1c` | `TRACKER.md` (wave-1236 row) |
| Korean FTS5 matching & rank (`wave-1229`) | Prototype (sqlite 3.54.1, Python 3.12.16, 5,000 rows, 1.72 MB raw) | Default: 5.57 MB, build 0.68 s; 2-syl 0 hits, compound-5 0 hits. Bigram 4-col: 13.25 MB (2.38x), build 2.38 s; all 5 query types 102–125 hits (0.38–0.76 ms), frequent 17.91 ms. Trigram: 4.71 MB, 2-syl/two-word unanswerable | Bigram 4-col implemented | `wave-1229/evidence/FTS-BENCH.txt` |
| Korean FTS5 real `LexicalIndex` (`wave-1229` R17) | 5,000 synthetic rows, host busy, sqlite 3.54.1; legacy `8a9ecbc` vs KLEX `ca40954` | Size: 7.29 -> 15.01 MB (2.06x, limit 4x PASS). Stage: 0.89 -> 2.66 s. `검색`: 0 -> 125 hits (1.99 ms). `한국어`: 125 hits (1.73 -> 2.62 ms). `한국어검색`: 0 -> 125 (3.30 ms). `한국어 검색`: 0 -> 125 (3.48 ms). `oauth`: 2 -> 102 (1.57 ms). Frequent Hangul (~50%): 2,172 -> 2,500 hits (24.53 -> 44.08 ms, limit 50 ms PASS). `ach` (83% rows): 4,158 hits (48.19 -> 55.64 ms, **ABOVE 50 ms**) | Accepted by lead (83%-match outlier, +15% on busy host); reopen if index > 20k rows or normal query > 50 ms | `wave-1229/evidence/REAL-BENCH.txt` |

The sealed C2 semantic search run was completed once and scored privately. Raw results stay private and aggregate figures remain unpublished under the owner decision of 2026-12-25. See the [tracker archive](../ops/lead/plan/archive/TRACKER-2026-12.md) and [Decisions](DECISIONS.md).

## 2. Search and ingest speed

### 2.1 Scale by file count (`kb_scale.py`, synthetic 60 lines/file)
| Question | Setting | Result | Decision | Source |
|---|---|---|---|---|
| Search baseline at 80 files | Pre-wave-1240 `dev` | 8.5 CPU s per search | Triggered wave-1240 | `TRACKER.md` (wave-1240 row) |
| Pre-INDEX linear estimates | Lead slopes prior to `46043d2` | Ingest ~0.0117 CPU s/carried source (~12 s at 1,000); search ~0.105 CPU s / ~0.44 s wall per source (60 s TTL cuts scan near 130–140 sources) | Superseded by actual `kb_scale.py` run below | `wave-1240/ANALYSIS.md` §9 |
| 100 files | `dev` `46043d2` (after 1240 L1–L6), busy host, 60 lines/file | First add 76 s (0.75 s/file); search **0.33 s**; disk 2 MB | Baseline post-STAMP | `wave-1241/ANALYSIS.md` §7; `TRACKER.md` |
| 300 files | Same | First add 257 s (0.90 s/file); search **0.93 s**; disk 6 MB | Linear ingest confirmed | `wave-1241/ANALYSIS.md` §7 |
| 500 files | Same | Add 1.0–1.1 s/file (400–800 range); search **2.34 s**; disk 10 MB | Approaching 3 s gate | `wave-1241/ANALYSIS.md` §7; `TRACKER.md` |
| 1,000 files | Same (raw output `results/scale-46043d2.txt`) | First add 1,056 s (~17.6 min, 0.89 s/file); search **3.19 s**; disk 19 MB | **Gate >= 3 s met**: triggered INDEX + RANKIDX (target < 1 s) | `wave-1241/ANALYSIS.md` §7; `TRACKER.md` |
| Re-add 300 unchanged files | Single-file path, `46043d2`, 100% CPU | 0.23 CPU s/file (1.11 s wall) | Folder add skips unchanged hashes (`wave-1241` L4) | `wave-1241/ANALYSIS.md` §7 |

Raw output: `ops/lead/plan/results/scale-46043d2.txt`.

Repeat on the ranked index (`a322330`, busy host, `ops/lead/plan/results/scale-a322330.txt`; ingest 1.6-1.7 s per file, 19 MB on disk and 1,743 s in total at 1,000 files):

| Files | Search, word in every file | Search, rare word |
|---|---|---|
| 250 | 1.11 s | 0.27 s |
| 500 | 3.04 s (CPU 2.11 s) | 0.47 s |
| 750 | 3.47 s (CPU 2.75 s) | 0.48 s |
| 1,000 | 4.89 s (CPU 3.81 s) | 0.72 s |

At `a322330`, the ranked index saved time when most files could be ruled out. A word that appeared in every file still opened every file and exceeded the 1 s target. Host load differed between the `46043d2` and `a322330` runs, which limits the comparison of their wall medians. See the raw outputs above.

CPU time of the common-word search at 1,000 files was 3.08 s on `46043d2` and 3.81 s on `a322330` (busy host, median of three, raw outputs above). These runs prompted the speed work. The acceptance target is below 1 s for the in-process CPU median of at least five samples at 1,000 files, with wall time reported alongside it. The owner dropped the separate idle-PC run of the two older commits on 2026-12-25. See [Decisions](DECISIONS.md) and [the search-speed plan, section 5](../ops/lead/plan/search-speed/PLAN.md#5-record-lead).

On 2026-12-26 from 09:46 to 09:51, the lead ran `kb_scale.py measure --samples 7` on merged `dev` at `e44bb06` with the kept 1,000-file invented corpus. The host busy fraction was 0.68 at the start while another project's tests were running. Both columns for each commit are medians of seven in-process samples. The baseline is the Gate 0 recomputation at `79afa1a`, [record lines 40 to 45](../ops/lead/plan/results/search-speed-79afa1a.jsonl). The merged run is in [measure-dev-e44bb06.jsonl](../ops/lead/plan/results/gate1/measure-dev-e44bb06.jsonl).

| Query | `79afa1a` CPU | `79afa1a` wall | `e44bb06` CPU | `e44bb06` wall |
|---|---:|---:|---:|---:|
| `morado` | 1.969 s | 1.978 s | 0.406 s | 0.402 s |
| `rare00` | 0.328 s | 0.318 s | 0.250 s | 0.246 s |
| `morado rare00` | 4.469 s | 4.611 s | 0.313 s | 0.308 s |
| `morado rare00 rare01` | 4.531 s | 4.587 s | 0.297 s | 0.300 s |

Gate 1 passed SS-1 through SS-10 as scoped on `e44bb06`. The common word met the CPU target and both partial-tier queries were also below 1 s. The `e44bb06` record shows 0 ingest calls, 0 migration calls and 458,897,580 service bytes before and after. The plan records that `git diff --name-only bf7bdfa e44bb06 -- src/cognia/contracts/` listed no files. The merge suite and reviews supply the evidence for output parity, authority, recovery and bounded opens. See the [Gate 1 acceptance in section 5](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

The SS-3 gate at `9d55be8` passed with a candidate-to-baseline CPU median ratio of 0.847 against the 1.10 limit. It used the same-session, interleaved `79afa1a` baseline with seven rounds of ten repeats per side and matching outputs. See [compare-fix5-rare00.jsonl](../ops/lead/plan/results/gate1/compare-fix5-rare00.jsonl). SS-9 at `9d55be8` passed the +50 MiB bound. In table order, the maximum peak working set changed by -0.4, +0.5, -6.3 and -5.9 MiB against `bf7bdfa`, using three fresh workers per query on each side. See the [baseline memory record](../ops/lead/plan/results/gate1/memory-baseline-fix5.jsonl) and the [candidate memory record](../ops/lead/plan/results/gate1/memory-fix5.jsonl).

Both results carry to `e44bb06` because `git diff --name-only 9d55be8 e44bb06 -- src` listed no files. NOT_RUN on merged `dev`: the SS-3 gate, the memory run, a profile, the static type check and live tests. Larger corpora were outside this run. See the [Gate 1 acceptance record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

### 2.2 Dense scan (`wave-1227` D8a, `numpy` matmul)
- Setting: `D8A-BENCH.txt`, lane tip `2d6b22e`, 2026-12-23 00:38, host busy (full suite running), Python 3.12.16, `numpy 2.5.5`, dim 384.

| Question | Result | Decision | Source |
|---|---|---|---|
| `scan_exact_dense`, 200 / 1,000 / 3,000 rows | 2.8 ms / 9.5 ms / **33.8 ms** (target <= 115 ms; `DECISIONS.md` rounds to 34 ms) | Accepted, merged `7aa49b6` | `wave-1227/evidence/D8A-BENCH.txt` |
| Hybrid search, 5,000 units | Before: 1,369 ms. After: **124 ms** cold, **4.9 ms** warm same query, **125 ms** new query (~11x speedup) | Accepted | `wave-1227/evidence/D8A-BENCH.txt`; `TRACKER.md` |
| Profile share (5,000 units) | `hybrid.search` 103%, `hybrid._rank` 100%, `exact_dense.scan_exact_dense` 74%, `_vector_scan` 65%, `flush` 20%, `add` 18%, `read_dense_placement` 11%, `fuse_ranked` 10%, `_scaled_norm` 8% | Scan dominates | `wave-1227/evidence/D8A-BENCH.txt` |
| D8b auth-set cache target | Authorized set **1.77 ms** + digest **1.72 ms** = **3.49 ms** per search (note: historical `kb-fit/PLAN.md` (outside the clone) gave 4.17 ms = 0.3% of 1,369 ms; `DECISIONS.md` D8 rounds to ~3 ms of 125 ms) | Deferred (low return vs revocation-key complexity) | `wave-1227/evidence/D8A-BENCH.txt` |
| NumPy numerical & scoring microbench | Max error `1.7e-16` at d=384 (bound `6.5e-14`), 20 repeats identical, `getsizeof(memoryview)` = 184 B, scoring gain **28x** (d=384) and **37–42x** (d=1024) | Accepted | Historical plan §7 quotes [ASSUMPTIONS.txt](../ops/lead/plan/wave-1227/evidence/ASSUMPTIONS.txt). The original plan is outside the clone. |

### 2.3 Pin verification & structural counts
| Question | Setting | Result | Decision | Source |
|---|---|---|---|---|
| `read_arm_pins` SHA-256 cost | In-memory hash of ~470 MiB `e5-small` weights (lead measurement) | ~0.34 s + one file read (cold read not measured) | Run once per `hybrid` / `embed` / semantic `doctor`; never cached | `wave-1239/ANALYSIS.md` §5 |
| Ingest `_carry` handles / ACL / SQL (`S=3 / 30`, `d=6`, `w=3`) | Counted from code (`wave-1240`), verified by tests | Handles `132 / 1,806 -> 8 / 8`; ACL under `projections/` `4 / 58 -> 0 / 0`; `suppressed` SQL `2 / 29 -> 1 / 1` | Implemented (`CARRY`) | `wave-1240/DESIGN.md` §10 |
| Search handles / ACL / hashes (`S=3 / 30`, `d=6`, `w=3`) | Counted from code (`wave-1240`) | Handles `232 / 2,176 -> 32 / 167` (SCOPE) `-> 27 / 81` (STAMP) `-> 26 / 26` (INDEX); ACL `54 / 378 -> 18 / 72 -> 17 / 17`; `file_digest` `9 / 90 -> 2 / 2`; `capture.sqlite` opens `5 / 32 -> 2 / 2` (VISBATCH) | L1–L6, INDEX (`e500028`) and RANKIDX (`0159783`) merged | `wave-1240/DESIGN.md` §10 |

### 2.4 Whole user path on Windows cmd (one run)
- Setting: 2026-12-25 00:08, `dev` `4bf7472`, **one run on one PC**, invented text, no model, no GPU, 127.0.0.1 only. Host load was not recorded.
- Run: the README steps after the install (setup, ingest, search, web, MCP, backup, restore, move), with the mistakes a user can make.
- Total **155 s**. Main steps (s): setup 0.89, first ingest 1.8, first search 1.48, folder ingest 3.89, web start 2.5, MCP tools 4.94, backup 1.58, restore 1.22, rebind 1.28, rebind after a move 1.03. These times include the start of the process.

| Question | Result | Decision | Source |
|---|---|---|---|
| Can a cmd user follow the README and recover from mistakes? | **64 pass, 16 fail, 3 not run**. Every step of the main path passed; the known answers were the same after restore and after the move | Main path accepted | `ops/lead/plan/user-path/user_path.py` |
| What failed in the product | 15 steps: A01-A03, B07, B10, B11, C10-C12, W05, F02, F03, F05, F12, F13. 13 refusals do not give the complete next command; two printed `COGNIA_HOME` lines are for PowerShell only | Fix in `wave-1244` | Same |
| What else failed | M04 (diagnostic): the old MCP handshake is refused and the supported version is named | No change | Same |
| What was not run | B00 install, G03 upgrade, G04 external drive | Not measured | Same |

Second run, 2026-12-25 01:55, after `wave-1244` (`dev` `6ed7e60`, same script, one run, 149 s): **79 pass, 1 fail, 3 not run**. The one is M04 (diagnostic, old MCP handshake); install, upgrade and the external drive are still not run.

Install and upgrade checks, 2026-12-28 17:43 to 17:49, candidate `0384d6a`, same setting, repaired runner; 3.13 alone, then the others two at a time. **Four of five pass.**

| Check | Result | Time |
| --- | --- | --- |
| Install, Python 3.13 with command line, web, MCP, backup, restore | 50 pass, 0 fail | 135 s |
| Install, Python 3.12 and 3.14 | 14 pass each, 0 fail | 50 s each |
| Upgrade from `6ed7e60` (schema 7 to 7) | 14 pass, 0 fail | 170 s |
| Upgrade from `acc0569` (schema 6 to 7) | 14 pass, 1 fail | 153 s |

The failure (U3-old-write): the old version, started by mistake on data that the new version has upgraded, refuses to write and leaves the data unchanged, but answers only `PERMANENT_FAILURE` without a reason, so the user does not learn why. Upgrade, reading, rollback to the checkpoint and reopening passed. No version with schema 6 was ever released. NOT_RUN: the external drive.

First run, 2026-12-28 16:57 to 17:02: Python 3.12 and 3.14 passed (14 each, 70 s). Python 3.13 was INCOMPLETE (46 pass, 0 fail, 150 s): the runner refused the web rows because `nvidia-smi` was in a PATH folder, which is so on every PC with an NVIDIA driver. The runner was repaired, not the product.

Rerun 2026-12-30 01:37 to 01:48, candidate `51912f4` on a clean clone, runner with the newer-format rows (two reviews, 95 and 96/100, the second static; unit tests 37 OK, 3 skipped). Every step passed at the first attempt: self-tests 27 s, the five start proofs about 95 s.

| Check | Result | Time |
| --- | --- | --- |
| Install, Python 3.13 (one receipt) | 50 pass, 0 fail | 168 s |
| Upgrade from `6ed7e60` (schema 7 to 7) | 15 pass, 0 fail | 170 s |
| Upgrade from `acc0569` (schema 6 to 7) | 16 pass, 0 fail | 149 s |

Each check also lists 6 rows as `not_in_scope`. On data of a newer format (injected version 8), in both upgrades, the candidate refuses with exit 1, `FAILED`, `PERMANENT_FAILURE`, `retryable` false and the text "This database uses a newer Cognia format. Cognia left your data unchanged. Install the newer version of Cognia. ..." (it goes on to the backup restore), and the data is identical before and after. The historical program of schema 6 on schema 7 data still answers only "Permanent failure.", which cannot be changed after the fact; its data stays unchanged, and the runner judges that row by refusal and preservation, as the plan specifies. NOT_RUN on this candidate: installs for Python 3.12 and 3.14 (only their start proofs ran; the release guide requires them before a release), the external drive, live tests, `pyright`. Record: `_pkg/plan/user-path/results-1230/` on the lead PC.

Candidate `859dbf3a217ebf97c324ca1ad6ee9fced2b2a310` was released on 2026-12-30. `main` fast-forwarded from `699ff42` to `859dbf3`. The annotated tag `v0.1.0` points to the candidate. The saved GitHub response identifies [Cognia v0.1.0](https://github.com/greatgc-flow/cognia/releases/tag/v0.1.0) as a published pre-release, with no latest release.

| Release check | Result | Time or evidence |
| --- | --- | --- |
| Five startup rehearsals | PASS, all exit 0 after retrying the 7-to-7 rehearsal | Initial 7-to-7 rehearsal exited 2 at the postflight deadline. Candidate startup log records the successful retry. |
| Install on Python 3.13, 3.14 and 3.12 | PASS, all exit 0 | 172 s, 76 s and 76 s, respectively. Candidate run log. |
| Upgrade 6 to 7 and 7 to 7 | PASS, both exit 0 | 217 s and 450 s, respectively. Candidate run log. |
| Published source archive, 2026-12-30 15:29 KST | PASS under the shared lock. Downloaded inventory of 526 files, zero missing, extra or denied. Python 3.13.17 install and quickstart smoke passed with Cognia 0.1.0, eight commands at exit 0. | Lock, inventory and smoke receipts. Two earlier attempts failed in the checker. Its invented profile lacked verifiably private permissions and its search assertion read the path from `source` instead of `origin`. The invented fixture now checks the product's anchor fields. |
| Reduced cloud-synced virtual-drive check | Omitted. The tool trial reportedly failed while verifying its own cleanup. | The published notes say “not done.” The trial receipt was unavailable for verification. [Repair follow-up](BACKLOG.md#i-first-release-follow-ups-2026-12-30). |

For the published candidate's startup, install and upgrade logs, see `release-logs` in the lead package archive `_pkg/archive/maint-20270101.zip`. The published source archive's lock, inventory and smoke receipts are under `r11` in the same archive.

### 2.5 Ingest cost by line count (pilot for the 50 MB rebuild item)

The lead ran `kb_scale.py prepare` once per shape on clean `dev` at `e44bb06` on 2026-12-26, 10:10:47–10:14:38. Times are wall time for the whole process. The host was busy with other work, with 77% CPU load and 15.0 GiB free RAM at the start. See [pilot.log](../ops/lead/plan/results/rebuild-50mb/pilot.log).

| Shape (body lines per file) | Total lines ingested | Wall | Receipt files | Service folder | Publication | Source |
|---|---:|---:|---:|---:|---:|---|
| 2 files × 60 | 122 | 4.6 s | 124 | 384,688 B | 663,068 B | [pilot-2x60.jsonl](../ops/lead/plan/results/rebuild-50mb/pilot-2x60.jsonl) |
| 2 files × 8,000 | 16,002 | 224.3 s | 16,004 | 5,124,272 B | 27,979,804 B | [pilot-2x8000.jsonl](../ops/lead/plan/results/rebuild-50mb/pilot-2x8000.jsonl) |

The lead counted the receipts. The [harness](../ops/lead/tools/bench/kb_scale.py) adds one marker line per file. The counts fit one batch receipt per ingested line plus one completion receipt per file. The lead's file walk of the kept 1,000-file fixture also counted 62,000 receipts for 60,000 body lines plus 1,000 marker lines. See [pilot plan, section 6](../ops/lead/plan/rebuild-50mb/PLAN.md#6-score-pilot-and-lead-decision-lead-2026-12-26-1015).

**INFERRED** marginal wall time for the two tested layouts was **13.8 ms per line** ((224.3 − 4.6) s ÷ 15,880 additional lines). The pilot held file count fixed at two. For a full run of roughly 50 MB of this text (about 800,000 lines), the lead extrapolated about 3.1 hours on a busy host and about 800,000 receipt files. For the projected layout of about 100 files with 8,000 body lines each, the lead estimated about 1.7 GB of logical bytes for service and publication combined. The harness sums logical file lengths. Allocated disk size was not measured. See [pilot plan, section 6](../ops/lead/plan/rebuild-50mb/PLAN.md#6-score-pilot-and-lead-decision-lead-2026-12-26-1015).

The harness called the CLI entry point with `kb ingest` in process and used the same capture-request path with a 120 s deadline. Both in-process captures of 8,000 body lines each succeeded. Individual capture times were not measured.

The full 50 MB ingest, CPU timing, repeats, an idle-host run, `kb reindex` on a large base, and deadline behavior for a standalone `cognia kb ingest` of one large file are **NOT_RUN**. The lead closed the measurement item because the added evidence from a full run did not justify about three hours of shared host time. See [pilot plan, section 6](../ops/lead/plan/rebuild-50mb/PLAN.md#6-score-pilot-and-lead-decision-lead-2026-12-26-1015).

## 3. Models and GPU

Reference host (`docs/DECISIONS.md`, M-O01): Windows 11 Pro for Workstations, RTX 3060 12 GiB (driver 610.88), 32 GiB RAM, 12 logical cores, NTFS volume, Python 3.12.16, `torch 2.11+cu128`.

| Model / profile | Setting | Recorded figures | Decision / status | Source |
|---|---|---|---|---|
| `Qwen3-1.7B Q4_K_M` (`llama.cpp b13171` cuda13) | GPU0, 127.0.0.1, ctx 4096, temp 0, seed 7 | VRAM cap **8 GiB** (est. `~1.1 + 0.25 + 4 = ~5.4 GiB` under old 1 MiB/tok formula); RAM cap **12 GiB**. Target `>= 20 tok/s` (QW1 live run 3 passed on GPU). Ready 120 s / req 60 s / run 300 s. | Approved X-PROFILE (2026-12-20); fail closed, no CPU/cloud fallback | `x-profile-packet/PACKET.md` and `PLAN_DETAILED.md` L0 (historical sources outside the clone) |
| `gemma4-12b` | `llama-server`, GPU0 monitored, two runs with the registered profile settings | 2026-12-26 11:10:32 report entry, startup 15 s. Free RAM / free commit (GB), GPU0 used (MiB) before **14.5 / 15.0, 1327**, at start **7.9 / 6.9, 8926**, after runs **7.5 / 6.4, 8931**, after stop **14.2 / 14.7, 1336**. Process private / working set at start **8585 / 7067 MB**, private after runs **8695 MB**. Logged prompt eval **130.58 ms / 21 tokens**, **6.22 ms/token**, **160.82 tok/s**. Logged generation **575.79 ms / 25 tokens**, **23.99 ms/token**, **41.68 tok/s**. **9/10** in each run, case 8 failed, **0** servers after stop. | trial only, no decision | [model trial report](../ops/lead/plan/llm-trial/RESULT.md) |
| `gemma4-12b-std` | `llama-server`, GPU0 monitored, two runs with the registered profile settings | 2026-12-26 11:15:22 report entry, startup 13 s. Free RAM / free commit (GB), GPU0 used (MiB) before **14.8 / 15.3, 1335**, at start **7.3 / 6.3, 9554**, after runs **7.1 / 6.2, 9563**, after stop **14.7 / 15.2, 1337**. Process private / working set at start **9207 / 7687 MB**, private after runs **9346 MB**. Logged prompt eval **124.89 ms / 21 tokens**, **5.95 ms/token**, **168.15 tok/s**. Logged generation **725.71 ms / 29 tokens**, **25.92 ms/token**, **38.58 tok/s**. **9/10** in each run, case 8 failed, **0** servers after stop. | trial only, no decision | [model trial report](../ops/lead/plan/llm-trial/RESULT.md) |
| Local model question latency | Hermes trial, `qwen4` (Qwen4-35B-A3B), 8 threads, 20 answerable questions with the base | median 42.6 s, 26.9 to 115.8 s | One run per question, small invented base; replaces the estimate of ~111 s | `hermes-trial/PLAN.md`, Result |
| `intfloat/multilingual-e5-small` | Rev `614241f622f53c4eeff9890bdc4f31cfecc418b3`, CPU, safetensors, mean pooling, 384-d, max 512 tok, batch 16 | ~470 MiB on disk; SHA-256 ~0.34 s in memory; disk est. 1.7 MB / 1k lines, 167 MB / 100k lines (computed) | Approved X-PROFILE embedder | `docs/DECISIONS.md`; `wave-1239/ANALYSIS.md` §5 |
| `intfloat/multilingual-e5-large` | 1024-d, CPU, safetensors | Est. ~3x slower and larger RAM than e5-small (not directly measured here) | QW2 comparison arm only (replaced `bge-m3`, which ships pickle) | `docs/DECISIONS.md` (2026-12-18); `PACKET.md` §3 |
| Acceptance / repro suites | `audit-1222` H1 (`490150b` vs `95aab15`); `audit-1222b` (9 tests); `audit-1222c` (4 tests); `audit-1223` (`8c2a697`, 9 tests); `audit-1225` (`7abb388`, 38 tests); `v1-gap` (`7abb388`, 6 tests) | H1 rerun: 33 passed (6 re-captures + 31 s real deadline ACCEPTED). `1222b`: 7 failed (HOST-a, 3.99 s) + 2 failed (HOST-b, 11.94 s). `1222c`: 4 failed (8.75 s). `1223`: 9 failed (27 s). `1225`: 11 failed / 27 passed (40 s). `v1-gap`: 6 failed (7.74 s). | All bugs reproduced on host before fix | Respective `HOST-RESULT.txt` / `HOST-*.log`; `TRACKER.md` |

The lead ran `llm_trial.ps1` with both profiles and a 90 min deadline. The lead recorded exit code 0 after the host-readiness wait from about 09:59 to 11:10. The wrapper waited for three consecutive readiness checks 60 s apart, requiring at least 4 GB free RAM, 10 GB free commit, the profile's minimum free GPU memory, and no detected test suite or existing `llama-server`. It checked for at least 1.5 GB free commit before each run. The launcher uses registered profiles. The wrapper and report give no runtime build, context size, or sampling values. [Tracker](../ops/lead/plan/TRACKER.md#next-work-and-waiting-items)

The report covers ten tool-use cases per run, spanning weather lookups, notes, commands and conversational requests. Every run missed the expected `run_command` call for `node --version` in case 8. The speed figures are the logged prompt and generation timings for a single task per profile. [Trial report](../ops/lead/plan/llm-trial/RESULT.md)

**NOT_RUN** for Gemma covers peak VRAM measurement beyond the reported GPU0-used snapshots, longer runs, and quality evaluation beyond the ten cases. The QW1/QW2 figures still missing from the available records are listed in [section 8](#8-not-measured-yet).

### 3.1 Hermes plumbing check (2026-12-27, product `9b673c6`, invented text, fake model)

Trial steps 1 and 2 of the [run plan](../ops/lead/plan/hermes-trial/STEP12.md): a staged copy of Hermes asked for `rare01`, a fake model on 127.0.0.1 called the tools, and the read-only Cognia server answered over stdio. The last of four runs met every condition of section 1 of the plan. It shows that the parts work together; it says nothing about answer quality.

| Item | Result |
|---|---|
| Tools seen by the model | exactly `mcp__cognia__kb_search` and `mcp__cognia__kb_read` |
| Read at the returned snapshot | `rare01`, `f1.md`, line 21; the span ID equals the search hit |
| Exit | Hermes 0, fake 0; the session gateway ended by itself (idle time set to 10 s, default 600 s) |
| Time | turn 63.4 s; whole run 90.3 s; fixture of 30 files 26.9 s; program copy 14.8 s with `robocopy /MT:16` (157.5 s without) |
| Request size | 61,665 / 63,789 / 65,889 bytes, of which 55,991 bytes are the two tool schemas; the product serves smaller ones since `f1aee19` ([section 3.2](#32-size-of-the-mcp-tool-schemas-2026-12-27)) |
| Connections | 165 samples, only 127.0.0.1; a connection shorter than the sampling interval can be missed |
| Install and live home | paths, lengths and times of 288,003 entries equal before and after; the comparison does not show what was read |

Runs 1 and 2 stopped at the fake: it did not answer Hermes' probes of a local server with 404, and Hermes hid the two tools behind its own tool search until that was switched off. Run 3 passed the tool path, and its clean-up stopped one process of another session because a process ID had been reused. The tracking now checks that the parent was alive, and that rule was tested with an invented process list.

### 3.2 Size of the MCP tool schemas (2026-12-27)

Since `f1aee19` a tool schema carries only the shared definitions it reaches. Bytes of compact JSON for the list without an allow-list, from [`estimate.py`](../ops/lead/plan/schema-size/estimate.py) on that product (it needs the `$defs` that later versions no longer serve); "before" is rebuilt from the contract files.

| Tool | Before | After |
|---|---|---|
| `kb_search` | 26,690 | 2,707 |
| `kb_read` | 26,334 | 2,899 |
| `kb_propose` (largest) | 31,308 | 6,216 |
| all nine tools | 242,885 | 26,987 (89% less) |

The tests give each request to the old and the new schema, with and without an allow-list, and get equal verdicts. Merged after 4,233 passes in the full non-live suite. A short trial with a real local model on 2026-12-27 got no accepted `kb_search` (`docs/HANDOFF.md`, Open issues). NOT_RUN: the full comparison.

Since `f0233fd` every reference is resolved in place, string fields carry their type, and no definition is served: 22,530 bytes for all nine tools, 1,994 for `kb_search`, 2,052 for `kb_read`, 7,607 for `kb_propose` (`json.dumps` of `stdio._input_schema` without spaces). Merged after 4,249 passes in the full non-live suite; the short trial on this version got 4 of 4 `kb_search` accepted ([STEP4, Runs](../ops/lead/plan/hermes-trial/STEP4.md#runs)).

Since `e28c1b6` every served field has a type of its own and closed references are joined: 21,024 bytes for all nine tools, 1,994 for `kb_search`, 1,834 for `kb_read`, 2,565 for `kb_evidence`, 6,537 for `kb_propose` (same method). Merged after 4,277 passes in the full non-live suite.

### 3.3 Hermes trial with a real local model (2026-12-27, `7c1af7f`, invented text)
Verdicts and limits: [trial plan, Result](../ops/lead/plan/hermes-trial/PLAN.md#result-2026-12-27-7c1af7f-qwen4-35-cases-in-three-runs).

| Point | Reading |
|---|---|
| Right file and line | 20 of 20 |
| No answer in the base | 4 of 5 said `NOT FOUND`, 1 timeout at 420 s, 0 invented |
| Lesson notes | 5 of 5 accepted; 3 of 3 copies without their entry ID refused |
| Median time | 42.6 s (answer found), 199.3 s (no answer in the base) |
| Five pairs, mean | 40.8 s with the base, 25.4 s without |
| First request | 479 tokens more with the base; served list of two tools 4,685 bytes |
| Connections | loopback only, 2,788 samples |
| Lowest free commit | 6.1 GiB |

**Repeat for H2 with a stop rule (2026-12-28, `e608130`, 11 cases).** 6 of 6 questions without an answer got `NOT FOUND` (median 77.5 s, at most 117.7 s, 1 to 3 searches), 5 of 5 control questions the right file and line (median 46.7 s); loopback only in 740 samples, lowest free commit 6.3 GiB. [Result and limits](../ops/lead/plan/hermes-trial/PLAN.md#result-of-the-repeat-for-h2-2026-12-28-e608130-qwen4-11-cases).

## 4. Test suite

### 4.1 Speedups and tooling
| Change | Before | After | Source |
|---|---|---|---|
| `at27-orders`: run each revocation order once (`test_publish.py`, merged `4ca7957`) | 494 s | **61 s** (~8.1x) | `TRACKER.md` |
| `merge_lane.sh` shared merge train (`.worktrees/merge-train`) | 1 full suite (8–17 min) per lane | 1 shared suite for all waiting lanes | `TRACKER.md` |
| `merge_lane.sh` failure isolation (estimate, 6 lanes) | ~27 min (full suite per lane) | ~10 min (failed files per lane + shared rerun; estimate) | `TRACKER.md` |
| `pt_shards.py` parallel shards | Single process | Default 3 shards (`PT_SHARDS=3`), balanced by `pt_durations.json` (fallback: file size) | `ops/lead/tools/pt_shards.py` |
| `lane_review.sh` Git-free export | Shared `.git` dropped reviews | Per-review export in `_pkg/tmp/rev/`, removed at end | `TRACKER.md` |
| `mcp` 2.4.1 upgrade trial | `mcp==2.3.0` | `tests/mcp`: 36 passed in 10 s (Python 3.12.16, isolated env; landed per `DECISIONS.md` 2026-12-23) | `TRACKER.md` |
| Import of 30 files, access checks | 74 | **19** | `TRACKER.md` |

### 4.2 Full non-live suite count progression (selected checkpoints)
| Commit / wave | Passed | Skipped | Time / notes | Source |
|---|---|---|---|---|
| `9d5eecd` (W0/W1 baseline) | 890 | 2 | 4 live deselected | `PLAN_DETAILED.md` L0 |
| `9f25747` (wave 5) | 1,220 | — | cx run | `HANDOFF.md` |
| `08472b1` (D5) | 1,245 | 2 | 0 failed | `HANDOFF.md` |
| `25916b0` (wave 6) | 1,282 | 2 | 12 live deselected | `HANDOFF.md` |
| `7aa49b6` (wave 1227) | 3,718 | — | | `TRACKER.md` |
| `95aab15` (wave 1226) | 3,744 | 7 | | `TRACKER.md` |
| `2052a70` (wave 1230) | 3,820 | 7 | | `TRACKER.md` |
| `5052f72` (wave 1228) | 3,838 | 8 | TRUNC `8ebbdb0`: 3,880 passed | `TRACKER.md` |
| `828c27e` (wave 1231 CSNAP) | 4,010 | 8 | | `TRACKER.md` |
| `ee694f8` (wave 1233 GGUFVAR) | 4,021 | 8 | FAKEPAR `64011a4`: 4,115 passed, 8 skipped | `TRACKER.md` |
| `06add1c` (wave 1236) | 4,103 | 8 | | `TRACKER.md` |
| `9f5792d` (wave 1234 RHAND) | 3,188 | 8 | 544 s (parallel branch subset) | `TRACKER.md` |
| `2a3d045` (wave 1238) | 3,228 | 8 | 223 s | `TRACKER.md` |
| `1675146` (wave 1235 LEADDOC) | 3,347 | 8 | 493.71 s | `TRACKER.md` |
| `d2cd38c` (wave 1240 DOCTOR) | 3,384 | 8 | SCOPE `7abb388`: 3,395 passed, 8 skipped | `TRACKER.md` |
| `4556981` (wave 1242) | 3,522 | 8 | | `TRACKER.md` |
| `aa94708` (wave 1237 ORIGIN) | 3,584 | 8 | 220 s | `TRACKER.md` |
| `8aa7389` (wave 1237 REMOVE, the tested fix; merged as `6e9d9bc`) | 3,619 | 8 | 600.74 s | `TRACKER.md` |
| `bc1b94e` (2026-12-23) | 3,713 | 9 | 269 s | merge receipt |
| `1b295f9` (wave 1239 SEMSVC) | 3,751 | 9 | 393 s; 28 deselected | merge receipt |
| `138e84a` (wave 1239 SEMWIN) | 3,761 | 9 | 497.74 s with other work on the PC; 28 deselected | merge receipt |
| `0159783` (RANKIDX) | 3,774 | 9 | 750.73 s with other work on the PC; 28 deselected | merge receipt |
| `bc6b723` (wave 1239 SEMCLI) | 3,782 | 9 | 301.17 s, 4 shards; 28 deselected | merge receipt |
| `548202f` (install-lease) | 3,789 | 9 | 283 s | merge receipt |
| `9707b6a` (wave 1243 ANSWERS) | 3,868 | 9 | 363 s beside other load; 28 deselected | merge receipt |
| `3eb5841` (wave 1243 STORAGE) | 3,970 | 9 | 414.75 s beside other load, 4 shards; 28 deselected | merge receipt |
| `cc89b04` (wave 1241 BACKUP) | 4,078 | 9 | 370 s | `merge-kb-backup.full.log` |
| `6ed7e60` (wave 1244 NEXTCMD) | 4,142 | 9 | 303.89 s, 4 shards (28 deselected) | `merge-next-command.full.log` |
| `89f86bd` (docs-readme lane) | 4,142 | 9 | 234.14 s, 4 shards (28 deselected) | `merge-docs-readme.full.log` |
| `cadac54` (lock update: httpcore2, httpx2, regex) | 4,142 | 9 | 204.88 s, 4 shards (28 deselected) | `merge-deps-update.full.log` |
| `8294fcd` (docs-state lane) | 4,142 | 9 | 206.96 s, 4 shards (28 deselected) | `merge-docs-state.full.log` |
| `3a67dc8` (docs-step2 lane) | 4,142 | 9 | 295.45 s, 4 shards (28 deselected) | `merge-docs-step2.full.log` |
| `01ce4da` (docs-step3 lane) | 4,142 | 9 | 276.09 s, 4 shards (28 deselected) | `merge-docs-step3.full.log` |
| `be70ba5` (kbread-hit) | 4,281 | 5 | 287.24 s, 4 shards (28 deselected) | `merge-kbread-hit.full.log` |
| `e9d826c` on `be70ba5` (packages of 2026-12-28), not merged | 4,280 | 5 | 302.77 s; 1 failed: path race in the artifact store, fixed in the next row | `merge-deps-1228.full.log` |
| `49c24c3` (path-race) | 4,283 | 5 | 248.29 s, 4 shards (28 deselected) | `merge-path-race.full.log` |
| `e8727e9` (packages of 2026-12-28) | 4,283 | 5 | 237.60 s, 4 shards (28 deselected) | `merge-deps-1228.full.log` |
| `6b13f75` (schema-newer, lane round 1) | 4,316 | 5 | 335.28 s, 3 shards (28 deselected) | `w8-schema-newer.run.log` |
| `07b7a87` (schema-newer, round 2) | 4,326 | 5 | 333.35 s, 3 shards (28 deselected) | `w8-SCHEMANEWER.go.log` |
| `8d970f2` (schema-newer merge) | 4,355 | 5 | 269.75 s, 4 shards (28 deselected) | `merge-schema-newer.full.log` |
| `2e14ca6` (Hermes link contract, HL0) | 4,370 | 5 | 220.22 s, 4 shards (28 deselected) | `merge-hermes-contract.full.log` |
| `596db75` (Hermes link reader, HR1) | 4,384 | 5 | 372.59 s, 4 shards (28 deselected) | `merge-hermes-reader.full.log` |
| `98d09db` (Hermes link process start, HR2) | 4,400 | 5 | 276.60 s, 4 shards (28 deselected) | `merge-hermes-serve.full.log` |
| `4f10776` (Hermes link withdrawal, HR3) | 4,418 | 5 | 250.25 s, 4 shards (28 deselected) | `merge-hermes-withdraw.full.log` |
| `20835ae` (Hermes link export writer, HE1; 2026-12-30 10:38 KST) | 4,433 | 5 | 250.75 s, 4 shards, all exit 0 (28 deselected, 36 warnings) | `merge-hermes-export.full.log` |
| `339ee8b` (HE2A source text; 2026-12-30) | 4,444 | 5 | 671.31 s, 4 shards, all exit 0 (28 deselected, 36 warnings); shared-PC long-run contention | `w8-HE2A.fix1.log`; focused: 39 passed in 19.52 s |
| `bd1c4ad` (HE2B source selection by grade and part integrity, feature `f6fd09d`) | 4,468 | 5 | 412.36 s, 4 shards, all exit 0 (28 deselected, 36 warnings) | Merge suite receipt |
| `859dbf3` (release archive cleanup, commits `91c9466`, `c08617b`, `125966b`) | 4,469 | 5 | 316.87 s, 4 shards, all exit 0 (28 deselected, 34 warnings) | Merge suite receipt. Review scores 98/81, 100/89, 100/100. `/ops export-ignore` keeps `ops/` in Git and excludes it from the source archive. The README opening drops internal review status and the README explains the archive scope. Eight metadata tests use plain names. The archive test uses committed attributes and checks the exact tracked file set outside `ops/` and the minimum inventory. |
| `aa47d49` (HE6A, HE6B and HE7 first publication, 2026-12-31) | 4,648 | 5 | 534.26 s, 4 shards, all exit 0 (28 deselected, 36 warnings) | Merge suite receipt (`merge-hermes-command.full.log`) |
| `f533b07` (two invented sample lists pinned, 2026-12-31) | 4,649 | 5 | 366.52 s, 4 shards, all exit 0 (28 deselected, 35 warnings); fourth run, after 1, 3 and 1 timeout failures in 870.03, 1,788.75 and 483.56 s | Merge suite receipt (`merge-he8-pins.full.log`) and the three kept failure logs |
| `f821648` (HE7R complete: replacement, withdrawal, retirement, repair, 2026-12-31) | 5,064 | 5 | 323.08 s, 4 shards, all exit 0 (28 deselected, 36 warnings) | Merge suite receipt (`merge-hermes-repair.full.log`) |
| `62c7953` (two invented trial exports pinned for the reader, 2026-12-31) | 5,064 | 5 | 316.70 s, 4 shards, all exit 0 (28 deselected, 36 warnings) | Merge suite receipt (`merge-he8-exports.full.log`) |

- HE7R refusal-memory follow-up: the final model walk reached 786,815 states and reported 959,503 runs. The walk and three sweeps of 21,648 starting states each finished in 78.8 s across three processes, exit 0, after refused runs were made to remember the withdrawals they saw. Source: HE7R refusal-memory result.
- Backlog 130 install-worker follow-up: 19 service test files under the shared lock gave 575 passed, 1 deselected and 5 warnings in 183 s. The cause of the original job with no end state after 10 s remains unproven. Source: backlog 130 investigation result.

HE7R `pyright` ran on the changed files. Its findings were outside the gate and were only partly read. Live tests, Linux, power loss and a real full disk were NOT_RUN.

### Invented first-publication trial (2026-12-31)

The knowledge-base side ran the exporter of `f533b07` on an invented repository of 78 files and 74 listed entries. It reported counts and codes. The expectation came from a separate author who did not run the exporter. The lead checked only that published and withheld add up to 74.

| Runs | Result |
|---|---|
| Base list | `OK`, 29 published, 45 withheld, 14 citations |
| One entry withdrawn in the decision store | `OK`, 20 published, 54 withheld, 9 citations |
| Unpinned list | `SOURCE_LIST_UNPINNED`, nothing published |
| Existing folder, archive or journal (3 runs) | `PUBLICATION_EXISTS`, nothing published (behaviour of `f533b07`; a newer export now replaces the published folder) |
| Unlisted source file | `OPEN_FINDING`, nothing published |
| Changed citation in the inventory; alias-only citation (2 runs) | `INVENTORY_COMPARISON_MISMATCH`, nothing published; an export number stays reserved |

All 9 runs matched. Not part of this trial: a Windows reader session, withdrawal by command, replacement, retirement and restore; they follow in the next one.

### Invented replacement, withdrawal and restore trial (2026-12-31)

The knowledge-base side ran a script written by the Cognia side on the same invented repository (Windows, Python 3.12.16). It reported codes, counts and digests; the lead did not see its files. The expected results came from its separate author and were fixed by digest before each run. A separate comparer checked them, and also checked the final files without the script.

| Stage | Commit | Result |
|---|---|---|
| 1: export, withdraw one entry, export again | `a08b874` | 3 of 3 steps as expected, 8.8 s. Published / withheld: 29/45, then 20/54. The withdrawn entry is in no file of the second export |
| 2: all cases, with the real reader over MCP standard input and output | `62c7953` | 27 cases, 105 steps, 63.2 s with three chains: 26 cases passed, 1 is a known limit. No file outside the expected places |

The 26 cases cover: higher, equal and lower export numbers; withdrawal of one and two entries, also with an unknown ID; an open reader session that is refused after a withdrawal; an old folder copied back; a folder held open by another program; a withdrawal and a repair cut short; older, lost or unreadable store, marker and journal, with the repair of each; a used confirmation; a blocked replacement; wrong arguments; two exports at once.

- **Known limit:** when the served folder, store, marker and journal are all put back together, the next export returns `OK` and publishes the withdrawn entry again. No record that the exporter reads then still holds the withdrawal.
- **Readings corrected after the expectation was fixed, not counted as matches:** the state after a blocked replacement and after a withdrawal with an open handle, and the history length in 15 cases. The design did not say that a reservation adds a history event only when the policy changed. History lengths and digests are therefore confirmed only against the rule of the code.
- **NOT_RUN:** the reader's answers beyond the script's own check, the number of audit rounds, states inside a step, power loss, Linux, real entries.

Merged on 2026-12-28: `be70ba5` (backlog 92), `49c24c3` (path race; elsewhere: backlog 93), `e8727e9` (`uv.lock`). `regex` comes only with the optional `torch` extra, so the suite does not cover the real tokenizer.

### 4.3 Lead tool checks (2026-12-25, after fix round 1d; Windows, Git Bash)

- Tool versions on the lead PC, checked 2026-12-28: Claude Code 2.1.358, Codex 0.180.0, Git for Windows 2.56.1.windows.2, GitHub CLI 2.108.0, uv 0.14.0, PowerShell 7.7.1, ripgrep 16.0.0, Node.js 26.15.1; PeerHub 0.47.24 with annotated-types 0.9.0 (package check clean, `diag health` OK; the ag probe is open, see [requests](requests.md#rest-of-step-10-tool-update)). Update rule: `docs/DECISIONS.md`, "Updates at a clean-up".
- Start from a clone: the clone proof on `0384d6a` (2026-12-28) gave 7 pass, 1 fail: `merge_selftest.sh` did not end within its 1,200 s on a busy PC. The cause is not proven; a repeat is open (step 11). The proof on `5fc1586` (2026-12-27) gave 8 pass, 0 fail.
- 2026-12-28, new launcher and routing: `merge_selftest.sh` 337 passed, `peer_route_test.sh` 65, `ask_selftest.sh` 37, 0 failed. Path check of the artifact store against a file that another thread keeps replacing, 12 s each: 7,244 refusals in 9,632 checks before the fix, 0 in 9,368 after it.
- `ops/lead/tools/merge_selftest.sh`: 276 passed, 0 failed (run by the fixer, 7 min 24 s, and again by one reviewer).
- `peer_route_test.sh`: 63 passed, 0 failed. `test_env_check.py` + `test_git_copy.py`: 84 passed. `bash -n`: 36 scripts, no error.
- `git_copy.py --check` passes for the lead copy under `ops/lead/` refreshed at the lane tip.
- Re-review scores, two reviewers: 85 and 87 first, 97 and 94 after round 1d.
- Shared peer base began on 2026-12-30 (`823898f`). The owner accepted it after a gate of checks. A file comparison stood in for pre-change probes, and existing sessions retained their old rules until restart. Three guard fixes at `3b4e82c` scored 88 then 95 with cx.
- Run on 2026-12-25 with the fixed tools (lead): two hand-lane merges in one suite gap; `clone_proof.py . dev` in a fresh clone of `cadac54`: pass=8 fail=0; `retention.py --apply`: 148 lanes, 3,416 files, 29.7 MB archived, errors=0. NOT_RUN: the real suite-stop path.
- Session guard hook, time per call (30 serial calls, 2,000-line invented transcript, 128 state files, system Python `-I`), median / p95 / max: author 77.84 / 90.51 / 124.28 ms, reviewer 88 / 127 / 173 ms. Targets: median under 80 ms (the reviewer's median is above it), p95 under 150 ms. Through the virtualenv launcher: 88.03 ms median (author).

### Group II release runbook

- Final release-runbook tests: 187 of 187 passed on Python 3.15.3 across three parallel parts with separate scratch directories. The parts ran 63, 62 and 62 tests in 378, 442 and 489 s respectively. Source: runbook fix round 5 result in the lead package archive `_pkg/archive/maint-20270101.zip`, under `g2-runbook5/RESULT.md`.

## 5. Delivery (scores, review rounds, quota)

### 5.1 Design gate scores (gate = 91)
| Package | Scores | Outcome | Source |
|---|---|---|---|
| wave-1223 (D7) | 69, 74 | STOPPED (external canon) | `TRACKER.md` |
| wave-1224 (K5) | 81, 89 | STOPPED (external canon) | `TRACKER.md` |
| wave-1225 (I2a/I2) | 81, 85 | STOPPED (external canon) | `TRACKER.md` |
| wave-1226 | 88, 89 | 5 small fixes applied directly; merged | `TRACKER.md` |
| wave-1227 | **93** | PASS; merged | `TRACKER.md` |
| wave-1228 | **92** | PASS; merged | `TRACKER.md` |
| wave-1229 | 88, **91** | PASS; merged | `TRACKER.md` |
| wave-1230 | 86, **91** | PASS; merged | `TRACKER.md` |
| wave-1231 | 81, **91** | PASS; A+D merged, B/N/C on hold | `TRACKER.md` |
| wave-1232 | 85, 90 | Small fixes applied directly; merged | `TRACKER.md` |
| wave-1233 | 80, 88 | Merged | `TRACKER.md` |
| wave-1234 | 81, 85, **97** | PASS; merged | `TRACKER.md` |
| wave-1235 | 89, 87 | Merged | `TRACKER.md` |
| wave-1236 | 87, **97** | PASS; merged | `TRACKER.md` |
| wave-1237 | 79, 78 | 9 points closed directly | `TRACKER.md` |
| wave-1238 | 90, **91** | PASS; merged | `TRACKER.md` |
| wave-1239 | **93** | PASS; all lanes merged (`bc6b723`) | `TRACKER.md` |
| wave-1240 | 84, 82, 89 | 6 points closed directly | `TRACKER.md` |
| wave-1241 | 75, 81 | Below the gate; the lead's edits wait for an independent score. CLAIM, MEASURE merged | `TRACKER.md` |
| wave-1242 | 60, 90 | 6 points closed directly; merged | `TRACKER.md` |
| wave-1243 | 83, 84, 75, 77 before the split. ANSWERS 91 on `b6ab506` | SURFACE and PYRANGE merged. ANSWERS is in implementation. STORAGE waits for its handover, a refresh and an independent score. | `TRACKER.md` |
| kb-fit | 82, 83, **93** | PASS (option A ratified) | `TRACKER.md` and historical `kb-fit/PLAN.md` (plan outside the clone) |

### 5.2 Quota and pacing (`ops/lead/tools/lane.conf`, `docs/DECISIONS.md`, `docs/WORKING-INSTRUCTIONS.md`)
- `CX_ADMIT_GAP` sets the configured interval between new `cx` lane starts.
- Clean-up archive (2026-12-23): `2,231` files and `71` merged branches archived; `_pkg/briefs`: `2,050` files archived, `21` kept (`TRACKER.md`).
- Per-lane dollar or token cost: **not recorded** in any read source.
- Second archive run the same day: `36` one-off files, all checked against their checksums before removal.

## 6. Rejected options (with the number that rejected them)

| Option | Number that rejected it | Why / alternative chosen | Source |
|---|---|---|---|
| One-line vectors (`line-v1`) for meaning search | 24 / **22** missed of 97 (worse than words-only 15 with terms) | Short terms add noise on single lines -> `near3-v1` (21 / 12) | `wave-1239/ANALYSIS.md` §10 |
| No cosine floor (0.0) | 21 to 89 missed across units | Unfiltered dense hits swamp word hits -> floor `0.82` | `wave-1239/ANALYSIS.md` §10 |
| Cosine floor `0.84` | Loses more question-alone hits than `0.82` | Kept `0.82` | `wave-1239/ANALYSIS.md` §10 |
| 300-char blocks for meaning search | 26 / **30** missed of 97 (worse than words-only 15) | Too coarse -> `near3-v1` | `wave-1239/ANALYSIS.md` §10 |
| Half weight (0.5) for meaning in RRF | Never clearly better than 1.0 | Kept equal weight `1.0` | `wave-1239/ANALYSIS.md` §10 |
| SQLite FTS5 trigram on `body` | 2-syllable & 2-word queries unanswerable (`< 3` chars); compound-5 = 0 hits | Bigram 4-column FTS5 | `wave-1229/evidence/FTS-BENCH.txt` |
| D8b epoch-keyed authorized-set cache | Saves `1.77 + 1.72 = 3.49 ms` of 125 ms (~2.8%; 0.3% pre-D8a) | Deferred; breaks revocation without epoch bump | `wave-1227/evidence/D8A-BENCH.txt` and historical `kb-fit/PLAN.md` (plan outside the clone) |
| `BAAI/bge-m3` @ `5617a9f` | Ships `pytorch_model.bin` (pickle) / ONNX only | Product forbids pickle -> `intfloat/multilingual-e5-large` | `docs/DECISIONS.md` (2026-12-18) |
| Legacy 384-cell V2 benchmark matrix | 384 Cartesian cells | Cut to 16 targeted corner cells (D3, later stopped) | `PLAN_DETAILED.md` changelog |
| `POSIX` held-fd scope (`SCOPE-POSIX`) | No measurable gain on Windows (only supported host) | Dropped | `wave-1240/DESIGN.md` §1 |
| Running 10,000-file scale bench before INDEX | 1,000 files already hit 3.19 s (gate >= 3 s) and 1,056 s ingest | Skipped; INDEX/RANKIDX started | `TRACKER.md` (wave-1240) |
| Re-adding unchanged files via single-file path | 0.23 CPU s/file (1.11 s wall at 100% CPU) | Folder add skips matching hashes | `wave-1241/ANALYSIS.md` §7 |

## 7. How to repeat

Run from the repository root or a worktree with `PYTHONPATH=<WT>/src`. `<PY>` is the Python interpreter from the project environment.

| Measurement | Command / script | Inputs |
|---|---|---|
| Meaning search unit/floor/weight sweep | `ops/lead/tools/semantic_bench.py SET_DIR RUNNER_PY MODEL_DIR CACHE_DIR [--threads 4] [--units ...] [--floors 0,.82,.84] [--weights 1,.5]` | Open synthetic set (`corpus/*.md`, `questions.jsonl`, `terms.json`, `lengths.json`, `answers.jsonl`, `compare.py`), `run_cognia.py`, pinned `e5-small` dir. Never point at the sealed set. |
| Scale ingest & search | Run `<PY> ops/lead/tools/bench/kb_scale.py` with one of these argument sets: `prepare --root <ROOT> --files 1000`, `measure --root <ROOT> --samples 7`, `profile --root <ROOT> --samples 3`, or `compare --root <ROOT> --baseline-src <BASE-SRC> --candidate-src <CAND-SRC> --baseline-rev <BASE-REV> --candidate-rev <CAND-REV>`. For SS-3, add `--gate ss3 --results-file <RECORD>`. | Invented text (seed 7, default 60 lines/file). Create the folder `%LOCALAPPDATA%/cognia-search-run` first (`prepare` refuses a run root whose parent folder is missing), choose a new run root below it for `prepare` and reuse the kept publication for the other modes. Use separate checked-out source trees for `compare`; with `--gate ss3` the baseline tree must be the source of commit `79afa1a`, whatever `<BASE-REV>` says. The harness file stays the current one. For `prepare`, `measure` and `profile`, `PYTHONPATH=<SRC>` selects the measured source; `compare` sets the source of each run itself from `--baseline-src` and `--candidate-src`. To repeat the recorded comparison, reuse the kept fixture. Every `prepare` run draws a new fixture identifier and stamps the commit of the source it imports. An ordinary `compare --results-file` appends its rows without checking fixture identifiers in earlier rows, so use a fresh results file for each new fixture. Only an SS-3 retry checks that its parent record has the same fixture identifier. For a fresh SS-3 baseline fixture, set `PYTHONPATH` to the `src` folder of a checkout of `79afa1a` before `prepare`. |
| Ingest cost by line count (§2.5) | Run `<PY> ops/lead/tools/bench/kb_scale.py` with `prepare --root <ROOT-60> --files 2 --lines 60 --seed 7` and `prepare --root <ROOT-8000> --files 2 --lines 8000 --seed 7`. | Invented text. Set `PYTHONPATH` to the `src` folder of a clean checkout of `e44bb06`. Use a separate new run root under the existing `%LOCALAPPDATA%/cognia-search-run` folder for each shape. Hold file count fixed at two and time the whole process. The harness calls the CLI entry point with `kb ingest` in process and uses the 120 s capture-request path. In the pilot, both 8,000-body-line captures succeeded. Individual capture times were not measured. Standalone large-file deadline behavior is NOT_RUN. |
| Whole user path (Windows only, 600 s limit) | `<PY> -B <PKG>/plan/user-path/user_path.py` after [restoring the lead files](../ops/lead/README.md#restore-and-continue). `<PKG>` is the restored package folder. Exit 0 pass, 1 fail, 2 incomplete, 3 not started | Invented text; makes one new folder in the user's profile and keeps it. |
| Full non-live suite (sharded) | `<PY> ops/lead/tools/pt_shards.py --root <WT> --log <LOG> --shards 3 tests` | Test tree + `ops/lead/tools/pt_durations.json` for balancing. |
| Dense scan (`D8a`) | Copy `ops/lead/plan/wave-1227/evidence/bench_dense.py` / `bench_hybrid.py` (3,000 x 384; 5,000 units) | `numpy` float32, dim 384. |
| Semantic sidecar scan (manual, 1k & 100k rows) | `PYTHONPATH=<WT>/src <PY> tests/storage/bench_semantic_scan.py` | No model needed; CPU only; synthetic unit-norm 384-d vectors. |
| Real `e5-small` live check | `PYTHONPATH=<WT>/src <PY> -m pytest -q -p no:cacheprovider -m live --rootdir <WT> tests/application/test_semantic_live.py -s` | Pinned local `e5-small` at `<data_root>/qw2/pins/e5-small.json`. |
| Korean FTS5 real index bench | `ops/lead/plan/wave-1229/evidence/bench_real.py` | 5,000 synthetic rows, legacy vs 4-col schema. |
| Host repro checks | `pytest -q -p no:cacheprovider <audit>/repro` | Private folder `AUDIT_PRIVATE_ROOT` under `%LOCALAPPDATA%\cognia-tests` where needed. |

## 8. Not measured yet

The search-speed Gate 1 merge at `e44bb06` has no `pyright` run (tool unavailable then) or live test run. See the [Gate 1 record](../ops/lead/plan/search-speed/PLAN.md#review-round-h5-the-merge-and-the-gate-1-acceptance-on-dev-lead-2026-12-26-0952).

- **Full 50 MB rebuild of invented text (NOT_RUN)**. The lead closed the measurement item because the added evidence did not justify about three hours of shared host time. The marginal estimate in [§2.5](#25-ingest-cost-by-line-count-pilot-for-the-50-mb-rebuild-item) covers the two tested layouts, each with two files.
- **Standalone command-line ingest of one large file against the 120 s capture deadline (NOT_RUN)**. The pilot used the same capture-request path through the in-process `kb ingest` CLI entry point. Both captures of 8,000 body lines each succeeded. Individual capture times were not measured.
- **Ingest pilot controls** (CPU timing, repeats and an idle-host run) and **`kb reindex` on a large base**.
- **Folder add of 1,000 files** (`wave-1241` L4): limit 30 min.
- **Cold disk read of `e5-small` weights** (~470 MiB) in `read_arm_pins` (`wave-1239` PLAN M6): only in-memory SHA-256 (~0.34 s) was measured.
- **Real `e5-small` throughput, RAM peak, and cosine gap** on `tests/application/semantic_calibration.json` (live test).
- **QW1/QW2 raw per-model VRAM peak, load time, and measured tok/s**: not present in the readable files (may be in archived briefs or outside allowed workspaces).
- **Gemma trial evidence gaps (NOT_RUN)** are listed in [section 3](#3-models-and-gpu).
- **KURE-v3 and `e5-base`** were not downloaded or measured. The KURE-v3 trial records give no publisher, immutable revision, size or licence. Package and model downloads remain on hold pending owner approval. The KURE-v3 trial was deferred by the [lead decision of 2026-12-26](DECISIONS.md#kure-v3-practice-trial-deferred-e5-small-stays-lead-decision-2026-12-26).
- **Hermes with a larger base** and with a second model (NOT_RUN); H1 to H6 are answered for one model and a small base ([section 3.3](#33-hermes-trial-with-a-real-local-model-2026-12-27-7c1af7f-invented-text)).
- **100k-unit SLOs (M-O06 / V2)**: FTS p95 <= 300 ms, hybrid p95 <= 1.5 s (V2 stopped under external-canon decision).
- **Per-lane dollar / token cost** and **real power cut / truly full disk / Linux portability run (`wave-1231` FU8)**.
