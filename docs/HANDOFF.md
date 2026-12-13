# Cognia handoff (canonical progress record)

## Now

D5 lane/d5-compare-live eb30777 committed (cx p2: red 5 / green 5 focused; NOT_RUN full suite, history/rankings/export/cancel oracles, browser, live). Next: R=2 review (rev_brief.sh d5-compare-live w5-d5-compare-live.md '<evidence>' 2, ag_rev.sh + second reviewer by PACE), then merge to dev. Owner pending: ratify past dev merges (audit High 1), X-ASSETS, browser slot, D2/D4/Q4, A4/A5 PROVISIONAL.

Blockers — Owner gates remain X-ASSETS pins, a manual browser slot, authorization for D2/D4/Q4 changes, and A4/A5 PROVISIONAL confirmations. The peerhub 0.43.0 upgrade is BLOCKED by active asks in session e4b and this session.

Current SHA — `dev` `9f25747` (pushed 2026-12-13).

## State (max 5 lines)

- D5 phase 1 dispatched to cx. The D5 LEAD DECISION (PROVISIONAL) is recorded in DECISIONS. PROVISIONAL safety decisions on dev are restricted to synthetic use.
- Wave 5 minors are merged. ag approved on static review, and cx reported 1,220 full non-live tests passed.
- Process audit complete. The session grant covers reviewed lane merges to `dev` and push. A merge to `main` requires owner approval.
- Merged lane worktrees and branches were removed. `.worktrees/tmp-basetemp` remains after a “Filename too long” error.

## Owner approvals (2026-12-12, valid while owner away ~8h)

- QW1: download official llama.cpp Windows CUDA release (ggml-org GitHub) + Qwen3-1.7B GGUF Q4_K_M (HF); run on 127.0.0.1 only.
- Reviews of cx code: ag first, cc fallback when ag quota is exhausted/hold.
- A1 W0-A decisions: lead records cx recommendations as PROVISIONAL in DECISIONS.md and may start W1-A; owner confirms later.
- New small, widely used PyPI deps and two-rejection review disputes: lead decides, logs reason here.
- Done: `jsonschema>=4.23` runtime dep (3a0af85).

See the [session log](#session-log) for lane and session history.

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).
- 2026-12-13 lead: wave 3 follow-ups and wave 4 merged on `dev` 7f5ad79.
- 2026-12-13 lead: C2, F2 and A5 merged on `dev` 155c3cd. D5 remains at OWNER_GATE.
- 2026-12-13 lead: pushed `dev` at `9f25747`. `1322221` updated peer duties in AGENTS.md for the audit, `ae8e199` recorded the D5 LEAD DECISION (PROVISIONAL) in DECISIONS, and `9f25747` merged `lane/w5-minors` (ag approved on static review, cx full non-live suite 1,220 passed). ag Info is tracked in `_pkg/briefs/rev-w5-minors.out.md` for bool cases in fusion tests, the SELECT-prefix assumption, and trigger wording deferred to the next migration.
- 2026-12-13 lead: process audit completed (`_pkg/briefs/audit-process.out.md`) with four High findings covering merge authority, restriction of PROVISIONAL safety decisions on dev to synthetic use, WIP limits exceeded, and review coverage after approval. Tool fixes were applied in unversioned `_pkg/tools` (Bash NOT_RUN by the auditor), and Claude memory was updated with the proposed edits. The owner granted reviewed lane merges to `dev` and push for this session. A merge to `main` requires owner approval.
