# X-SLO: performance, capacity and recovery targets

Source: owner decisions 2026-12 (all draft defaults accepted), implemented by lane NC1 `nc-policy-config` (dev 9b6fc5f); table generated from that lane's VERDICT.md.

Config: one file, `service.toml` (`COGNIA_SERVICE_CONFIG` or `%LOCALAPPDATA%/cognia/service.toml`), tables `[policy]` and `[slo]`; template `src/cognia/application/service.example.toml`. Unknown keys, wrong types, out-of-range values and malformed TOML fail closed (`UNKNOWN_CONFIG_KEY`, `INVALID_CONFIG_TYPE`, `OUT_OF_RANGE`, `INVALID_CONFIG_SYNTAX`). Fixed invariants cannot be set.

Shipped behaviour (NC1 fix5): with no file, every limit keeps pre-NC1 behaviour; config only tightens. Currently configurable keys:

- `policy.approval_ttl_max_seconds`: off unless set (example: 604,800)
- `policy.wiki_cooldown_seconds`: on (604,800)
- `slo.query_fanout_cap`: off unless set (example: 8)
- `slo.query_hard_deadline_ms`: off unless set (example: 5,000)
- `slo.disk_free_floor_bytes`: off unless set (example: 20 GiB)

Open follow-ups: enforce the approval TTL cap on the production approval path (`compiler/proposal.py`, `storage/commit.py`) and measure TTL from trusted issuance time; bind Wiki cooldown when a production Wiki maintenance operation exists; apply the config-location check to lab startup (`wiring.py`); align malformed-TOML diagnostics between evidence and lab startup; make the remaining tunables configurable when their consumers land.

## Values (31)

| Value | Classification | TOML key | Approved default | Status |
|---|---|---|---|---|
| `query_fanout_cap` | tunable | `slo.query_fanout_cap` | 8 partition targets per wave | wired to consumer |
| `query_hard_deadline` | tunable | `slo.query_hard_deadline_ms` | 5,000 ms excluding LLM generation | wired to consumer |
| `disk_free_space_reserve` (absolute floor) | tunable | `slo.disk_free_floor_bytes` | 20 GiB | wired to consumer |
| `disk_free_space_reserve` (shadow rebuild) | tunable | — | At least 2× active generation size | approved default, not yet configurable (no consumer) |
| `disk_free_space_reserve` (disk warning) | tunable | — | Above 70% volume usage | approved default, not yet configurable (no consumer) |
| `target_corpus_scale` | tunable | — | 10,000 and 100,000 units | approved default, not yet configurable (no consumer) |
| `target_partitions` | tunable | — | 2, 8, 32 | approved default, not yet configurable (no consumer) |
| `admitted_worker_slots` | tunable | — | 1–8 | approved default, not yet configurable (no consumer) |
| `foreground_reserved_slots` | tunable | — | 1 | approved default, not yet configurable (no consumer) |
| `concurrent_queries` | tunable | — | 1 and 4 clients | approved default, not yet configurable (no consumer) |
| `bulk_queue_cap` | tunable | — | 256 | approved default, not yet configurable (no consumer) |
| `benchmark_repeats_and_samples` | tunable | — | At least 3 repeats and 1,000 samples per tail estimate where practical (one sample = one planned query in one repeat, counted per method; a missing sample makes the cell insufficient) | approved default, not yet configurable (no consumer) |
| `vram_cap` | tunable | — | 8 GiB | approved default, not yet configurable (no consumer) |
| `ram_cap` | tunable | — | 12 GiB | approved default, not yet configurable (no consumer) |
| `dense_scan_batch_cap` | tunable | — | 64 MiB | approved default, not yet configurable (no consumer) |
| `exact_lookup_latency_100k` | tunable | — | 50 / 300 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `fts_search_latency_100k` | tunable | — | 80 / 300 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `dense_exact_scan_latency_100k` | tunable | — | 450 / 1,200 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `hybrid_search_latency_100k` | tunable | — | 600 / 1,500 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `lineage_one_hop_latency_100k` | tunable | — | 50 / 300 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `context_pack_latency_100k` | tunable | — | 650 / 1,800 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `capture_ingest_latency` | tunable | — | 100 / 500 ms p50 / p95 | approved default, not yet configurable (no consumer) |
| `llm_gpu_throughput_and_timeouts` | tunable | — | 20 tokens/s minimum, ready/request/compile/budget 120/60/120/300 s, 1 repair | approved default, not yet configurable (no consumer) |
| `lease_heartbeat_and_retry` | tunable | — | 60 s TTL, 15 s heartbeat, 3 attempts, 4 s backoff cap, 2 rebases | approved default, not yet configurable (no consumer) |
| `cpu_ram_vram_reserve` | tunable | — | 1 logical core, 20 GiB RAM, 4 GiB VRAM | approved default, not yet configurable (no consumer) |
| `projection_lag_max` | tunable | — | 10 / 60 / 300 s for one document / 1% at 10k / 1% at 100k | approved default, not yet configurable (no consumer) |
| `queue_oldest_age_max` | tunable | — | 5 s foreground, 300 s bulk, promotion within 8 eligible dispatches | approved default, not yet configurable (no consumer) |
| `rpo_catastrophic_backup_seconds` | tunable | — | 86,400 s, 0 s after explicit pre-migration backup | approved default, not yet configurable (no consumer) |
| `rto_crash_restart_seconds` | tunable | — | 30 s | approved default, not yet configurable (no consumer) |
| `rto_backup_restore_seconds` | tunable | — | 180 s at 10k, 900 s at 100k | approved default, not yet configurable (no consumer) |
| `rpo_crash_restart_seconds` | fixed_invariant | — | 0 s | fixed_invariant |
