# X-POLICY: safety invariants and governance tunables

Source: owner decisions 2026-12 (all draft defaults accepted), implemented by lane NC1 `nc-policy-config` (dev 9b6fc5f); table generated from that lane's VERDICT.md.

Config: one file, `service.toml` (`COGNIA_SERVICE_CONFIG` or `%LOCALAPPDATA%/cognia/service.toml`), tables `[policy]` and `[slo]`; template `src/cognia/application/service.example.toml`. Unknown keys, wrong types, out-of-range values and malformed TOML fail closed (`UNKNOWN_CONFIG_KEY`, `INVALID_CONFIG_TYPE`, `OUT_OF_RANGE`, `INVALID_CONFIG_SYNTAX`). Fixed invariants cannot be set.

Shipped behaviour (NC1 fix5): with no file, every limit keeps pre-NC1 behaviour; config only tightens. Currently configurable keys:

- `policy.approval_ttl_max_seconds`: off unless set (example: 604,800)
- `policy.wiki_cooldown_seconds`: on (604,800)
- `slo.query_fanout_cap`: off unless set (example: 8)
- `slo.query_hard_deadline_ms`: off unless set (example: 5,000)
- `slo.disk_free_floor_bytes`: off unless set (example: 20 GiB)

Open follow-ups: add the production approval producer and commit command and pass the configured cap through them (ND3 made the cap a required argument on every commit entry point and measures it from the signed issuance time), with tests that a capped v1 and an overlong v2 approval change no canonical revision, outbox or receipt state; reject an out-of-range negative cap with the normal validation error; show the config error code in the CLI when a malformed service TOML makes evidence `UNAVAILABLE`; bind Wiki cooldown when a production Wiki maintenance operation exists; make the remaining tunables configurable when their consumers land.

## Values (28)

| Value | Classification | TOML key | Approved default | Status |
|---|---|---|---|---|
| `approval_ttl_max` | tunable | `policy.approval_ttl_max_seconds` | 604,800 s | wired to consumer |
| `wiki_maintenance_and_cooldown` (cooldown) | tunable | `policy.wiki_cooldown_seconds` | 604,800 s | wired to consumer |
| `wiki_maintenance_and_cooldown` (split threshold) | tunable | — | Over 3,000 tokens | approved default, not yet configurable (no consumer) |
| `wiki_maintenance_and_cooldown` (merge threshold) | tunable | — | Under 1,250 tokens | approved default, not yet configurable (no consumer) |
| `wiki_maintenance_and_cooldown` (pass cap) | tunable | — | 64 nodes | approved default, not yet configurable (no consumer) |
| `lab_data_root_and_cap` | tunable | — | D:/Engram2/workspace/cognia-data, 300 GiB | approved default, not yet configurable (no consumer) |
| `cursor_ttl_and_key` | tunable | — | 300 s TTL, 32-byte in-process key rotated on restart | approved default, not yet configurable (no consumer) |
| `snapshot_pin_ttl` | tunable | — | 60 s | approved default, not yet configurable (no consumer) |
| `external_deny_ledger_custody` | tunable | — | %LOCALAPPDATA%/cognia/ledger | approved default, not yet configurable (no consumer) |
| `backup_retention_and_cadence` | tunable | — | One per mutation day plus pre-migration, 7 daily, 4 weekly, 30 days max | approved default, not yet configurable (no consumer) |
| `audit_and_restore_drill_cadence` | tunable | — | 7-day integrity audit, 30-day restore drill | approved default, not yet configurable (no consumer) |
| `protected_data_admission` | fixed_invariant | — | Denied | fixed_invariant |
| `network_egress_policy` | fixed_invariant | — | Deny all outbound calls | fixed_invariant |
| `service_config_location` | fixed_invariant | — | COGNIA_SERVICE_CONFIG or %LOCALAPPDATA%/cognia/service.toml | fixed_invariant |
| `registered_import_roots` | fixed_invariant | — | Explicit allowlist with marker and no reparse points | fixed_invariant |
| `data_root_acl_and_lock` | fixed_invariant | — | Private NTFS ACL and exclusive lock | fixed_invariant |
| `namespace_acl_roles` | fixed_invariant | — | Owner and reader, default deny, hidden existence returns 404 | fixed_invariant |
| `independent_review_and_promotion` | fixed_invariant | — | Distinct human reviewer with verified signature, zero automatic promotions | fixed_invariant |
| `raw_and_canonical_retention` | fixed_invariant | — | Indefinite until authorized revocation and purge | fixed_invariant |
| `audit_and_receipt_retention` | fixed_invariant | — | Indefinite, redacted metadata only | fixed_invariant |
| `legal_hold_authority` | fixed_invariant | — | Owner only, hold blocks erasure | fixed_invariant |
| `deletion_permit_policy` | fixed_invariant | — | Two-party purge permit | fixed_invariant |
| `backup_retirement_on_purge` | fixed_invariant | — | Pending until verified retirement receipt | fixed_invariant |
| `backup_encryption_and_key_custody` | fixed_invariant | — | None for MVP data, DPAPI and AES-256-GCM required for protected data | fixed_invariant |
| `restore_activation_policy` | fixed_invariant | — | Verify only in isolation with ledger replay before cutover | fixed_invariant |
| `startup_recovery_policy` | fixed_invariant | — | Fail closed, repair only from verified copies | fixed_invariant |
| `trust_temporal_and_correction_policy` | fixed_invariant | — | Half-open UTC bitemporal intervals, no self-corroboration | fixed_invariant |
| `model_device_concurrency` | fixed_invariant | — | One exclusive GPU0 LLM and one CPU embedding batch | fixed_invariant |
