# Cognia handoff (canonical progress record)

## Now

Resume: read `_pkg/briefs/qw1-live3.log` (QW1 live rerun after CUDA fix) and `_pkg/briefs/plan-astra-r2.out.md` (astra plan round 2) -> fable re-score (target >= 91) -> merge A1 -> QW1 -> W1-A into dev.

## State (max 5 lines)

- `dev` 2026-12-13: D1 merged (6f27e30, ag delta: 1-14 fixed; hostile-card DOM browser test deferred NOT_RUN) and B2 merged (ag delta approve); 275 tests pass; pushed.
- QW1 `lane/qw1-wiring` (dev merged in; ag review approve, 302 pass): durable AdmissionJobStore on SQLite; lead fixes after review: HF regional CDN `*.cdn.hf.co` allowlist (live run 1 failed on redirect), nvidia-smi 610 `CUDA UMD Version` parse + cuda13 runtime for any 13.x driver (cuda-13.5 build verified listing CUDA0 on driver 610.88/UMD 13.3). Live run 2 loaded on CPU (variant mis-select); live run 3 PASSED 2026-12-13 (GPU cuda load, HF install, WebUI chat, tok/s>=20 asserted; exact tok/s not logged), log `_pkg/briefs/qw1-live3.log`. These two lead fixes are not yet reviewed (delta review cx or ag before merge).
- A1 `lane/a1-cks-contracts` 6bd3e2b: 10 cx-review findings fixed (554 pass); ag delta: finding 1 (manifest) and 2 (vector lookup) verified false positives by lead (MANIFEST was excluded from the inlined diff; tests pass); finding 3 (AnchorV1_1 path-like ids) -> cx `fix-a1c` in flight. W1-A `lane/w1a-capture`: 3 ag findings fixed, ag delta approve, A1 6bd3e2b merged in, 572 pass; merge after A1.
- Plan: astra `_pkg/plan/PLAN_DETAILED.md` r1 scored 76 by fable (`SCORE_fable_r1.md`; r1 backup `PLAN_DETAILED.r1.md`); r2 written by astra (stream cognia-plan-astra), not yet re-scored. Owner wants >= 91, then execute the plan in parallel waves.
- Env: peerhub stream names must be unique per peer (reuse -> ask_stream_peer_mismatch); ag needs no-tools inline briefs; cx venv still broken (lead re-runs tests); worktree tests must not rely on the venv editable install (subprocess child imports dev src).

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

1. QW1 live PASSED (run 3). Get a delta review of the two lead fixes (CDN allowlist 'B1: allow HF regional CDN', CUDA UMD parse) then merge A1 (after `fix-a1c` + lead re-run) -> QW1 -> W1-A into dev (`--no-ff`), full suite, push.
2. Plan: fable re-scores r2 with the same rubric (write `SCORE_fable_r2.md`); < 91 -> one more astra round with the audit inline; still < 91 -> escalate to owner.
3. Execute the >= 91 plan: dispatch the first wave briefs to cx (unique streams), reviews ag first (no-tools inline diffs), cc fallback.
4. Owner: confirm PROVISIONAL DTO-01..08 (+ A1 freeze entries proposed in `.worktrees/a1-cks-contracts/VERDICT.md`); decide env fixes; Playwright (browser harness) dep for UI DOM tests.

## Session log

- 2026-12-12 lead: baseline docs on main; approvals recorded; venv (.venv, Python 3.12.16, torch 2.11+cu128 CUDA OK); lab contracts frozen; 6 lanes dispatched; B3 merged; AGENTS.md gained owner file/document discipline and peer onboarding (GEMINI.md, CLAUDE.md pointers).

Resume: Cognia lead, read D:/Engram2/workspace/cognia/docs/HANDOFF.md Now/State/Next; check `_pkg/briefs/{fix-d1,fix-b2,rev-a1,qw1,w1a}.log` for EXIT=. Old resume: `cd D:/Engram2/workspace/cognia` (branch dev) and read docs/HANDOFF.md Now/Next; check peers with `peerhub diag running`.
