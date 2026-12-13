# Cognia handoff (canonical progress record)

## Now

Next session first (2026-12-13 late): (0) owner asked for an independent process audit: cx astra ask in flight (`_pkg/briefs/audit-process.md` -> `audit-process.out.md`, reply `audit-process.reply.md`, log ends EXIT=); astra edits `_pkg/tools/*.sh` and `AGENTS.md` uncommitted -> lead reviews the diff summary, commits AGENTS.md, applies "PROPOSED MEMORY EDITS" to Claude memory, reports to owner. (a) `lane/w5-minors` a236b5f committed, cx green (full non-live 1220 passed / 0 failed; trigger wording deferred, migration 4 frozen) -> one ag review (`rev_brief.sh w5-minors w5-minors.md`, `ag_rev.sh`) -> merge to dev -> push. (b) D5 design ready: `_pkg/briefs/d5-design.out.md` (one shared durable compare job, 4 arms serial via Q4; 8 lab HTTP rows incl. CANCELLED -> 409 PROVISIONAL) -> lead records LEAD DECISION (PROVISIONAL) in DECISIONS, then dispatch D5 offline scope (`w5_dispatch.sh D5 d5-compare-live`); owner: X-ASSETS, browser slot, authorize D2/D4/Q4 changes. (c) peerhub 0.43.0 upgrade plan READY but other sessions' processes still running; upgrade only after they close. cx cannot write git (lead commits/merges); fable reviewer = Claude subagent (model fable).

Now: (1) Owner confirms the A4 PROVISIONAL decisions (identity binding, signer/policy custody, canonical encoding, publication baseline; seams in `src/cognia/storage/commit.py`), the `_COMMITTABLE_STATES` vocabulary (`PENDING_REVIEW`, `COMMIT_READY`), the A5 scope-gating rule, source-scope partition, X-ASSETS pins, X-POLICY (retention/hold/key custody), and the gold dataset owner/adjudicator. (2) Follow-up minors: A5 needs a pinning test for `filter_visible` raising TIMEOUT/CONFLICT on read failure and a `DenyLedgerView` docstring covering empty mapping DENIED and trusted partition-set completeness. C2 needs explicit errors in place of asserts and negative-path tests. F2 needs INVALID_REQUEST negative tests. (3) Draft wave 6 blocks after the D5 decision.

D5 `d5-compare-live` has yet to start. OWNER_GATE: X-ASSETS pins and a manual browser slot (Playwright deferred). The lead must first freeze four-arm CLI/UI composition and lab HTTP mappings, including CANCELLED.

Wave 5 blocks: `_pkg/briefs/w5-*.block.txt`. Dispatcher: `_pkg/tools/w5_dispatch.sh`; phase 2: `w5_p2.sh` (cx runs red itself).

Deferred: B6 backoff-vs-cancel and waiting-job claims need a B5 API change. A4 source-scope partition (owner answer on W1-A source identity), compensation inversion and removal-delta coverage gate any compensation surface. F1/Q4 pyright NOT_RUN.

Lead decisions: tmp-basetemp ag Major (scope) rejected as lead-authorized. A4 migration numbering frozen: 1 authority, 2 proposal guards, 3 commit.

## State (max 5 lines)

- `dev` 155c3cd 2026-12-13: waves 1-4 and part of wave 5 merged. Wave 5: C2 `c2-spans`, F2 `f2-fusion` (ag approve), A5 `a5-deny` (R=2; migration 4 registered and frozen; fail-closed intersecting-partition gating PROVISIONAL in DECISIONS). Full non-live suite: 1200 passed / 0 failed / 2 skipped / 12 deselected. The cx sandbox cannot create `git index.lock`. The lead commits/merges and cx edits/tests only. Review-class asks are read-only (no temp dir). Run tests with `--class implement --writable`.
- Owner 2026-12-13: confirmed DTO-01..08 + A1 freeze (DECISIONS 4b49c7e, 18 codes); deferred Playwright and cuda12 pin; approved peerhub 0.43.0 upgrade when no asks run (blocked so far by another session's ask).
- Env fixed 2026-12-13 (owner approved): Users:RX on the venv base interpreter (cx can run tests; verify on Q3 phase 2), stale mdflow editable removed from `_sys/env/venv`, 17 merged worktrees and lane branches removed. 2 symlink tests skip without Windows Developer Mode.
- Open: E0 F5 (capture signature pins) optional; ~/.gemini/GEMINI.md "Keep identical in" comment still names D:/Engram1 paths (codex/claude global copies absent under D:/Engram2/.engram).
- Env: peerhub stream names unique per peer; ag needs no-tools inline briefs; ag G-7D nearly exhausted (use fable as 2nd reviewer, F-7D under pace); worktree tests use `PYTHONPATH=<wt>/src`; .py files LF, docs/DECISIONS.md CRLF.

## Owner approvals (2026-12-12, valid while owner away ~8h)

- QW1: download official llama.cpp Windows CUDA release (ggml-org GitHub) + Qwen3-1.7B GGUF Q4_K_M (HF); run on 127.0.0.1 only.
- Reviews of cx code: ag first, cc fallback when ag quota is exhausted/hold.
- A1 W0-A decisions: lead records cx recommendations as PROVISIONAL in DECISIONS.md and may start W1-A; owner confirms later.
- New small, widely used PyPI deps and two-rejection review disputes: lead decides, logs reason here.
- Done: `jsonschema>=4.23` runtime dep (3a0af85).

## Lanes

| Lane | Task | Status |
|---|---|---|
| A | W0-A CKS contract candidate (A1) -> lead approval -> W1-A MFX01,02,14,15 | in flight |
| B | Q1 B1 artifacts, B2 engines; B3 merged | in flight |
| C | Q2a C1 datasets (fixing review findings) -> Q2b comparative smoke | in flight |
| D | Q3a D1 facade/WebUI/CLI (fakes) -> real wiring `build_service` | in flight |

## Next actions

1. Wave 1: when each `_pkg/briefs/w1-<lane>.p1.log` shows EXIT=, run the lane's test file (red), reply on its stream with the red cause, then review and merge each lane; then dispatch wave 2 briefs (Q2, D2, A3, B5 in the plan).
2. peerhub 0.43.0 upgrade once `peerhub update --plan` is not BLOCKED.
3. Owner: Users:RX on the venv base interpreter for cx; hatchling dev dep (optional).

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).
- 2026-12-13 lead: wave 3 follow-ups and wave 4 merged on `dev` 7f5ad79.
- 2026-12-13 lead: C2, F2 and A5 merged on `dev` 155c3cd. D5 remains at OWNER_GATE.

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; review wave 1 lanes (see Now). Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
