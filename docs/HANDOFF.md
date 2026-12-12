# Cognia handoff (canonical progress record)

## Now

Plan r2 re-score by fable (`_pkg/plan/SCORE_fable_r2.md`) -> >= 91: dispatch wave 1 briefs; < 91: one more astra round with the audit inline.

## State (max 5 lines)

- `dev` 929a97c (pushed 2026-12-13): A1 (d843d1e fix-a1c, lead-verified 1-line schema regex + 24 tests; no peer re-review), QW1 and W1-A merged `--no-ff`; full suite 890 passed, 2 skipped, 4 deselected (live).
- QW1 lead fixes: cx delta review -> 2 fixed (CUDA header spacing, ASCII redirect-host guard with isolating test red on old code), finding 1 declined and accepted by cx delta2 (CUDA 12.x -> CPU is pre-existing; only cuda13 pinned).
- Follow-up: cuda12 runtime pin (new scope, plan backlog). Hostile-card DOM browser test still NOT_RUN (needs Playwright decision).
- Plan: astra r2 (71 WPs, 29 waves, self-score 93) awaiting independent fable re-score.
- Env: peerhub stream names unique per peer; ag needs no-tools inline briefs; cx venv broken (cx cannot run tests; lead re-runs); worktree tests use `PYTHONPATH=src`; worktree files are LF (`.gitattributes eol=lf`).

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

1. Plan: fable r2 score >= 91 -> step 2; else one astra round with the audit inline; still < 91 -> escalate to owner.
2. Execute the plan: dispatch the first wave briefs to cx (unique streams), reviews of cx code by ag (no-tools inline diffs), cc fallback; merge each wave into dev before the next.
3. Owner: confirm PROVISIONAL DTO-01..08 (+ A1 freeze entries in `.worktrees/a1-cks-contracts/VERDICT.md`); env fixes (cx venv); Playwright dep for UI DOM tests; cuda12 runtime pin.

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; check `_pkg/plan/SCORE_fable_r2.md`. Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
