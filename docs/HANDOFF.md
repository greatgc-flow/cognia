# Cognia handoff (canonical progress record)

## Now

Wave 1 of `_pkg/plan/PLAN_DETAILED.md` (r3, fable 96/100, `SCORE_fable_r3.md`): Q1, D1b, A2, B4 on cx (streams `cognia-w1-<lane>`, worktrees `.worktrees/{q1-spec,d1b-comparison,a2-migrations,b4-workflow}`), phase 1 = tests only -> lead runs red -> phase 2 implement -> review (ag; fable when ag is low) -> merge.

## State (max 5 lines)

- `dev` 20f23ad pushed 2026-12-13: E0 merged (ports TaskSpec/HandlerSpec/Lease, packaged CKS root lookup, W1-A upgrade fixture; ag approve + fable approve after delta); full suite 902 passed, 3 skipped, 4 deselected (live). Earlier today A1, QW1, W1-A merged.
- Owner 2026-12-13: confirmed DTO-01..08 + A1 freeze (DECISIONS 4b49c7e, 18 codes); deferred Playwright and cuda12 pin; approved peerhub 0.43.0 upgrade when no asks run (blocked so far by another session's ask).
- cx cannot run the project venv: sandbox cannot read the base interpreter (`_sys/env/python-versions/3.12/pbs-...`, owner-only ACL). A Users:RX grant needs owner approval (auto mode blocked it); peerhub issue #1044. Until then the lead runs every red/green.
- Open: hatchling not in the dev group, so the real wheel build test skips (simulated wheel-layout test covers lookup); E0 F5 (capture signature pins) optional.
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

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; check `_pkg/briefs/w1-*.p1.log` for EXIT=. Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
