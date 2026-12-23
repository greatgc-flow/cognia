# Wave 1240 — ANALYSIS

Base: cognia `dev` read on 2026-12-23 with 1238 ORDER merged (REQUIREMENTS, Base). Commit id not confirmed (`git -C` denied). Every file:line below was read in that checkout. Counts are hand-derived (DESIGN §10); nothing was run. [A] = estimate.

## 1. Call paths

**Ingest.** `application/ingest.py:417, 429, 461` → `Publisher.publish` (729) → `_publish` (737-769):
1. `_connect(lexical)` + `BEGIN IMMEDIATE` (751); `_inventory` (755) for the new source only; `_manifest` (758; body 439-450, `_hash_file` 444).
2. **`_carry`** (762; body 771-792): `_connect(root/_STATE)` (776), snapshot (777); per carried source: superseded (782-783), `suppressed` (784; `generation.py:18`, one recursive CTE `deny.py:116-128` per ref), `_digest`/namespace (786), **`_staged`** (788; 543-564: 2 `_directory` walks + 2 `_qualify`), **`_verified_and_intact`** (789; 453-468: 3 × `_file` + `file_digest`).
3. `_swap` (768) → INSERT (833) with the whole carried dict.

**Search.** `kb search` → `_search_hits` (`evidence.py:346`) → `search_pinned(..., rank=rank)` (360) → exact sort (366-368), `matches[:limit]` (369).
1. `pin` (846) → `current` (575) → `_root` (513-530).
2. `search_pinned` (1007-1045): `_pinned` (856-871: `_root` 860 + `_connect(state)` 861). Loop 1019-1036 per source: `_allowed` (1021) → `visible` (`evidence.py:226-239`) → `resolve_source` per ref (233; one `capture.sqlite` `_connect` each, 106); `_staged` (1026); `_verified_and_intact` (1027, 3 hashes); `_connect` (1030); `lookup` with a source filter (1034). Final phase 1037-1045: pin check, then `_allowed` per hit, missing and legacy ref.
3. Ranked (`rank` set, 1009-1010) → `_search_ranked` (927-1005): loop 939-960 (`_allowed` 941, `_staged` 946, `_verified_and_intact` 947), `_partial_tier` (881-925, `_reopened` 873-879 re-runs `_staged` 875 + `_verified_and_intact` 876), guard 984-986, `_allowed` 991, 1003-1004.

**Other readers.** `legacy_sources` (1047-1075, renewal 1066-1071; caller `evidence.py:201`); `lookup_pinned` (1077-1079 = `search_pinned` hits; caller `_locate` `evidence.py:425`); `read_pinned` (1081-1105, **no production caller**: Grep of `src/` finds only the definition).

**Doctor.** `cli/evidence.py:25` → `execute` handler table (`evidence.py:150`) → `_doctor` (530-549). `_capabilities` (484-486) calls `_doctor`. `_ROUTE_REFS["doctor"] = (None,)` (`evidence_config.py:25`), checked by `authorize` at 50, so a doctor-action publisher sees no source (DESIGN §6 uses action `search`).

## 2. Deadline (finding 7)

The request deadline is checked only at admission: `application/guard.py:84-97`. Inside cognia, `deadline_at` is read only by `_capture` (`evidence.py:259`); `deadline_ms` (140-142) only exposes the cap. **Search has no deadline check**, and this wave adds none (lead decision 8). The only in-scan limit is the pin TTL (`_PIN_TTL`, `publish.py:37`): today `search_pinned` never renews it, so a scan longer than the TTL returns `stale` → UNAVAILABLE (RENEW fixes this). `read_pinned` has no production caller, so damaged carried wiki/dense (F4) is today caught by nothing on the `kb` path except search's own hash of all 3 files (1027); after STAMP it is caught only by `kb doctor` (DOCTOR lands before STAMP).

## 3. Counted cost (findings 2, 3, 4)

DESIGN §10 has every row with its derivation. Headline at S = 3 / 30 (d=6, w=3, M=H=2):

| | today | after |
|---|---|---|
| ingest handles per `_carry` | 132 / 1806 | 8 / 8 (CARRY) |
| ingest ACL reads under `root/projections` | 4 / 58 | 0 / 0 (CARRY) |
| search handles | 232 / 2176 | 32 / 167 (SCOPE), 27 / 81 (STAMP), 26 / 26 (INDEX) |
| search ACL reads | 54 / 378 | 18 / 72 (SCOPE), 17 / 17 (INDEX) |
| search `file_digest` | 9 / 90 | 2 / 2 (STAMP) |
| `visible` calls / `capture.sqlite` opens via `kb` | 5 / 32 | 2 / 2 (VISBATCH) |
| `ctypes.WinDLL` per handle / per ACL read | 1 / 2 | 0 (SCOPE / WINAPI) |

Per-source search handles today: `_staged` 4d+8, three `_file` 3(d+4), `_connect` d+4 = 8d+24 (scorer's "≈d+4 per source in `_connect`" is this last term). Per carried source in ingest: `_staged` 4d+8 + three `_file` 3(d+4) = 7d+20 (as the scorer said). The state DB (`publish.py:776, 861`) costs d+2 handles and d+1+w ACL reads per connection: `_directory(root)` d+1 + file 1; `_qualify_tree(root)` d+1 (319-331) + w (341-350).

## 4. Manifest growth

Each `evidence_generation` row holds the full carried dict, ≈ 0.4–0.5 KB per entry [A]; total ≈ S²/2 × 0.5 KB ≈ 250 MB at 1,000 sources [A]. It costs disk and backup (`portable.py:20, 50`), not ingest time. LEDGER (gated) fixes it.

## 5. Callers of what changes

| Function | Callers (Grep of `src/`, `tests/`) |
|---|---|
| `_carry` | `publish.py:762` |
| `suppressed` | `publish.py:784`; `test_generation.py`. `suppressed_many` is new; `suppressed` stays |
| `_staged` | `publish.py:688, 718, 745, 788, 875, 946, 1026, 1061, 1092`; patched at `test_publish.py:872, 890, 1261`, `test_publish_rank.py:64` |
| `_verified_and_intact` | `publish.py:789, 876, 947, 1027, 1062, 1092` |
| `_allowed` | `publish.py:638, 685, 716, 723, 819, 941, 991, 1003-1004, 1021, 1042-1044, 1060, 1075, 1090, 1103`; patched at `test_publish_rank.py:65` |
| `Publisher._root` | patched `lambda ctx:` at `test_publish.py:1244, 1277`, `test_commit.py:648`; `lambda *a, **kw:` at `test_publish.py:1128, 1177, 1297, 1340, 1649` |
| `_connect` / `_qualified_path` | `storage/namespace.py`, `evidence.py:106, 283-284`; patched `lambda *a, **kw:` at `test_publish.py:1129, 1178, 1245, 1278, 1317, 1347, 1650`, `test_commit.py:649`; `authority(path, *, create)` at `test_namespace.py:315` |
| `_private` / `_qualify` / `_qualify_tree` | patched in `tests/storage/conftest.py`, `test_private_storage.py` (33-389), `test_namespace.py` (35-639), `test_publish.py:213, 623` |
| `search_pinned` / `lookup_pinned` | `evidence.py:360, 425`; tests in §6 |
| `_doctor` / `_capabilities` | `evidence.py:150`; `test_evidence.py:500`, `test_evidence_read.py`, `test_evidence_config.py` |

**Consequence (found in the self-check).** New keyword arguments on `_root` / `_staged` / `_connect` would break the `lambda ctx:` and `lambda root, key:` patches above. So the scope is carried by a module `ContextVar` (DESIGN §4.1), no signature changes (REQUIREMENTS must-not-change 4), and the scope is lazy so a call whose openers are patched opens no handle. VISBATCH stops calling `_allowed` in the search loops, so `test_publish_rank.py:61-65` (revokes S1 by patching `reader._allowed`) would fail at line 70 (`stale` stays False because the patched `_allowed` is never called); VISBATCH rewrites it to patch `reader._visible` (DESIGN §2).

## 6. Tests that touch a changed check

| Test | Relies on | After (lane) | Verdict |
|---|---|---|---|
| `test_publish.py:629` MFX17 literal first | per-source `lookup` | unchanged `lookup`; INDEX routes the literal | green |
| `test_publish.py:649` lookup across a pointer swap | pin per generation | RENEW adds clock reads; the pinned manifest is unchanged | green |
| `test_publish.py:699, 719` invalid pin / other generation → `[]` | `_pinned` → None first | unchanged | green |
| `test_publish.py:761` no schema statements on `/lexical.sqlite` | PRAGMA + SELECT only | same; the catalogue name differs | green |
| `test_publish.py:863, 879` legacy pin renewal (`_staged` patched `(root, key)`) | `legacy_sources` | signature unchanged (ContextVar) | green |
| `test_publish.py:925` ranks per source | per-source rank | same `lookup` | green |
| `test_publish.py:1228-1246`, `1250-1292` (`_root` `lambda ctx:`, `_staged` `lambda root, key:`, `_file` → BytesIO) | patched openers | no new arguments; lazy scope opens nothing; metadata check before any open | green |
| `test_publish_rank.py:33, 73, 91` ranked order / rank=None / no schema | ORDER | batch visibility, same subset | green |
| `test_publish_rank.py:47-70` revoked stats source | `_allowed` patch | **rewritten in VISBATCH** (lines 52-65 only) | red-after-VISBATCH → rewritten |
| `test_generation.py:138-191` unverified legacy | 455-456 | same check, no I/O (CARRY, STAMP) | green |
| `test_generation.py:238-249` carried DELETE blocks publish | `_carry` hash | **rewritten (D1)**: swaps; search lists A missing | rewritten in CARRY |
| `test_evidence.py:718-735` damage partial/strict | search hash | stat → hash → missing; under INDEX both match "watermark", so A is routed | green |
| `test_evidence.py:747-754` hidden not named | `_allowed` | batch verdict | green |
| `test_evidence.py:500` MFX19 status by name | names | new entries have new names | green |
| `test_r_search_silent_empty.py:25-47` (wiki damaged) | search hashes wiki | after STAMP wiki is not hashed by search; B served (F4 → doctor) | green |
| `test_private_storage.py:386-392`, conftest `_private` patches | `publish._private` at call time | memo misses call the module global | green |

## 7. Visibility window (VISBATCH)

Today each source is checked (1021) just before it is opened, and again in the final phase. After VISBATCH the pre-loop check covers the whole loop; a ref revoked mid-scan may be opened, and its hits are still dropped by the final-phase batch check under `_visibility_guard` (1037). Today the same open-after-revoke race exists between 1021 and 1026; the window is longer, the outcome (no hit, no name) is the same. S3 is read as "not visible at the call's visibility decision" (F11 test `test_revoked_during_scan_dropped`).

## 8. Where a finding is partly wrong (evidence)

- **Finding 2 ("V `authorize` calls").** `authorize` is in memory (`evidence.py:220-223` → `policy.authorize`), no I/O. INDEX keeps O(V) in-memory `authorize` and lists it in R10; the I/O parts are fixed as asked (1 catalogue stat, ⌈V/400⌉ `catalogue_member` reads, one batched visibility call, no per-source `lstat`).
- **Finding 4 ("about 9").** The state connection is exactly d+1+w ACL reads (8–10 at d=6) and d+2 handles; R1 states the constant.
- **Finding 3.** Accepted: per-source search `_connect` is d+4 (10 at d=6) and the carried-source cost 7d+20, as the scorer wrote; the full per-source search cost is 8d+24.
- All other findings are accepted.

## 9. Lead timing and profile (finding 9)

Lead slopes (lead's runs, not this session's): ingest ≈ 0.0117 CPU s per carried source (≈ 12 s at 1,000); search ≈ 0.105 CPU s and ≈ 0.44 s wall per source, so the 60 s TTL cuts a scan at ≈ 130–140 sources [A]. These are estimates. Before INDEX the lead runs the read-only per-source profile (the search half of `_pkg/tools/bench/kb_scale.py 1000 100 profile`: time per phase — visibility, open, stat, lookup, confirm). If search at 1,000 files is < 3 s after STAMP, INDEX/RANKIDX/LEDGER wait for an owner need (PLAN, Gate).
