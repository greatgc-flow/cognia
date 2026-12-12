# Cognia handoff (canonical progress record)

## Now

Collect in-flight lane results, review, merge into `dev`; then QW1 live wiring (real llama.cpp + small model -> install -> chat WebUI).

## State (max 5 lines)

- `dev`: lab contracts lab/1 + B3 (job store, admission, host probe) merged; 64 tests pass. `main`: docs only.
- In flight (worktrees `.worktrees/<lane>`, local branches `lane/<lane>`): B1 artifacts (cx batch `cognia-q1-w1`), B2 engines (same batch), D1 web/app/CLI DONE (70 tests, committed on lane/d1-web, awaiting cx review; proposed contract adds: Planner/Installer/EngineRegistry ports, cache probe, staged-file reaper, retry use case), A1 CKS W0 contracts (Claude opus), C1 datasets fix (cx stream `cognia-fix-c1`; review cx: changes_required, 7 major).
- Peer outputs: `D:/Engram2/workspace/_pkg/briefs/*.out.md`, logs `*.log`, batch receipt `batch1.receipt.json`; deferred minors `followups.md`. Recover lost asks: `peerhub diag running`, `peerhub result ID --full`.
- Known: cx read-only sandbox could not run `.venv` python (pytest NOT_RUN in its review); check whether writable asks can. PACE rule: cc < ag, cx (cx implements and reviews Claude code; ag reviews cx code; no new Claude subagents).
- NOT_RUN: UI01-24 (except contract/unit parts), MFX all, G1-G4, real model/download, browser smoke.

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

1. Per lane result: commit in its worktree, cross-family review (`peerhub ask ag|cx --class review`, brief template in `_pkg/briefs/rev-*.md`), fix via cx, merge `lane/*` into `dev`, run full tests, push `dev`.
2. Rebase open worktrees on `dev` so peers see updated `AGENTS.md` (discipline + onboarding).
3. Lead approves A1 decisions in `docs/DECISIONS.md`, then dispatch W1-A/W2-A to cx.
4. QW1 live: pin llama.cpp release (fill `runtimes.toml` size/sha256 from a verified download), install a small GGUF (e.g. Qwen3-1.7B GGUF), chat via WebUI; record evidence.

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).

Resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
