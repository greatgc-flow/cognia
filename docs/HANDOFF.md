# Cognia handoff (canonical progress record)

## Now

Collect the 6 in-flight cx asks below (each writes `_pkg/briefs/<name>.out.md` and `EXIT=` in `<name>.log`), commit/review/merge per lane, then QW1 live run.

## State (max 5 lines)

- `dev` 033b382+merges: lab/1, B3, B1 (ag approve), C1 (ag delta approve); 135 tests pass; pushed. `main`: docs only. jsonschema dep added (3a0af85). DTO-01..08 PROVISIONAL in DECISIONS.md.
- In flight (cx): `fix-d1` (D1 15 review findings, worktree d1-web), `fix-b2` (B2 6 findings from ag, b2-engines), `rev-a1` (cx reviews A1 bbe9269, Claude-written), `qw1` (build_service real wiring + runtimes.toml b13171 pins, worktree qw1-wiring = dev+D1+B1+B2+C1 trial merge, 232 pass), `w1a` (W1-A capture MFX01/02/14/15 on lane/w1a-capture from A1). Stream `cognia-a1` is stale (killed duplicate; Claude subagent delivered A1).
- llama.cpp b13171 Windows zips verified (sha256 == GitHub digest) in `_pkg/downloads/llamacpp-b13171/`; model for QW1: unsloth/Qwen3-1.7B-GGUF Q4_K_M. Host RTX 3060 12 GB, driver 610.88.
- Env issues (owner decision; audit dispatch was blocked because it granted access to user config dirs): (1) ag read_file denied under gitignored `cognia/.worktrees/` -> reviews must inline diffs (`rev-*.inline.md`) or move worktrees outside the repo; (2) cx sandbox cannot start `.venv` python (base `_sys/env/python-versions/3.12/pbs-...` read-denied) -> cx tests NOT_RUN, lead re-runs; (3) `peerhub result` cannot find batch-* replies; (4) review briefs: ag = file read tool, cx = read-only shell.
- NOT_RUN: UI01-24 (except unit parts), MFX all, G1-G4, real model/download/chat, browser smoke, DTO-07 app invariants.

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

1. Per finished ask: lead re-runs the lane tests in the venv, commits in the worktree; fixes get delta re-review (ag for cx code via inline diff; cx for Claude code); merge `lane/*` into `dev` (`--no-ff`), full tests, push `dev`. Order: D1 -> B2 -> A1 -> QW1 (rebase/merge qw1-wiring onto new dev) -> W1-A.
2. QW1 live: run the `live` tests from qw1-wiring (runtime from local zips, model install, one chat turn, tok/s >= 20 GPU); record evidence here.
3. Then dispatch W2-A (B, needs W0-A + Q1) and Q2b (C comparative smoke) to cx.
4. Owner: confirm PROVISIONAL DTO-01..08; decide env fixes above.

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; check `_pkg/briefs/{fix-d1,fix-b2,rev-a1,qw1,w1a}.log` for EXIT=. Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
