# Cognia handoff (canonical progress record)

## Now

Wave 1 implemented and lead-verified green on 4 lanes (committed, NOT yet reviewed/merged): Q1 `lane/q1-spec` bfd35ec, D1b `lane/d1b-comparison` a230f62, A2 `lane/a2-migrations` e359045 (live windows_lock 1 passed), B4 `lane/b4-workflow` 19171ee. Red 7/7/7/10 failed as expected; lane suites 909/909/909/912 passed. Next: one independent review each (ag inline no-tools; ag G-7D ~2% so use fable for the rest), fix, merge each `--no-ff` into dev, full suite, push; then wave 2 (Q2, D2, A3, B5) with the same 2-phase flow (`_pkg/briefs/w1-*.md` show the brief pattern). D1b proposes lab error codes UNSUPPORTED_FORMAT, INVALID_MAPPING, SPLIT_MISSING (lead decides).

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

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; review wave 1 lanes (see Now). Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
