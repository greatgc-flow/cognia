# Cognia handoff (canonical progress record)

## Now

- Owner 2026-12-13 (astra 1/3-cost period): save cc tokens; use multiple independent fresh cx.astra sessions for analysis, design, planning, scoring and reviews; ag and cc not used. ag read-only blocked: saved probe row is FAIL (missing structured denial), fingerprint matches (`_pkg/briefs/diag-ag-ro.out.md`).
- Read-only asks fail with `workspace_changed` when any lane commit touches the shared `.git-common`; do no git writes while read-only asks run on lane worktrees. Improve loop uses independent clone `_pkg/an-repo`.
- Tools in `_pkg/tools`: `lane_ci.sh` (commit + full), `lane_review.sh` (R fresh astra reviewers; `REV_BASE`/`REV_EXTRA` for scoped delta review via `rev_brief.sh`), `lane_fix.sh` (writable astra fix). `improve_loop.sh` scorer uses two fresh astra sessions, score=min.
- Merged + pushed: F4 → dev `d392925` (R=2 astra approve r3). E2a → dev `406a785` (owner-approved test-only exception: bounded kill of an unacknowledged real child, failure reported; full 1,366 passed, 3 skipped). Wave 8 F4/E2a done.
- OVERNIGHT AUTOPILOT (owner 2026-12-13: run unattended, all recommended options approved). M2 `lane/m2-storage` (owner approved design A + threat model: admins/SYSTEM/service identity trusted; defend other local principals). Phase 1+2 uncommitted: 18 new tests green, but 14 existing tests/storage failed (Windows qualification too strict). fix1 dispatched (`_pkg/briefs/w8-m2-storage.fix1.md`; reply `.fix1.out.md`/`.log`; if the log lacks EXIT, fetch via `peerhub result`). Loop: lead runs tests/storage → if green `lane_ci.sh m2-storage` → `lane_review.sh m2-storage 2` → fix via `lane_fix.sh` (≤2 review rounds, then scoped `REV_BASE`/`REV_EXTRA` recheck) → merge to dev + full + push. Then E2a M2 skip unskip (lane D follow-up), and start the top IMPROVE_PLAN items (WIP ≤2 lanes).
- Improve loop (`_pkg/plan/IMPROVE_LOOP.log`): r1 84, r2 90 (a=91, b=90); r3 running. On DONE ≥91, execute IMPROVE_PLAN top items via astra lanes; on STOP, report the last deductions to the owner.
- This HANDOFF edit is uncommitted (no git writes while the M2 fix1 ask runs); commit it with the next lane commit.
- Escalate to owner only: same-point rejection ×2 after a fix round, main merges, new deps outside rules, destructive ops.

## State (max 5 lines)

- Current SHA — `dev` `55b8340` (pushed 2026-12-13). Owner pending: ratify past dev merges (audit High 1), X-ASSETS, browser slot, D2/D4/Q4, A4/A5 PROVISIONAL, CANCELLED→409, D6 init stub, X-PROFILE.
- Peerhub — Installed 0.43.2 FAIL on its own ag read-only tool-denial probe; repo HEAD (unreleased v0.43.2+9) installed in `D:/Engram2/_sys/env/venv`. ag read-only is BLOCKED: saved probe row FAIL (missing structured denial), matching fingerprint (`_pkg/briefs/diag-ag-ro.out.md`). Codex 0.177.4.
- E1 — Merged tree `f3b5262`; lead full non-live PASS: lane 1,296 passed, 2 skipped; merged dev 1,300 passed, 2 skipped, 12 live deselected. M2 issue #1 awaits owner approval of design A and threat model; E2a retains a reasoned M2 skip. NOT_RUN: NTFS process-death, POSIX race checks, live, pyright. Integration-pending: real T3 receipt producer and A5 policy/ledger writers must honor binding and CAS visibility guard.
- Waves 6–7 — F3 merged `3b1d60e`; C3 `ab1dbea` and D6 `25916b0`. Lead full non-live on `25916b0`: 1,282 passed, 2 skipped, 12 live deselected. NOT_RUN: live, pyright, browser.
- Owner instructions adopted (`docs/WORKING-INSTRUCTIONS.md`, `0867874`). Audit complete. Session grant covers reviewed merges to `dev` and push. Merging to `main` requires owner approval. PROVISIONAL safety decisions on dev are synthetic-only. Environment/upstream: cx sandbox pytest dirs with mode `0o700` can be unlistable (Python 3.12 Windows ACL). Avoid `--basetemp` and `PYTEST_ADDOPTS`. Lead runs tests outside the sandbox if setup errors recur.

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
- 2026-12-13 lead: D5 merged and pushed to `dev` at `08472b1` after review and the owner-directed one-line fix. The second review used a fresh cx session with limited independence. Recorded the provisional CANCELLED HTTP 409 mapping pending owner confirmation. cx full non-live suite: 1,245 passed, 2 skipped, 0 failed. NOT_RUN: 12 live, browser/JS, four-arm parity (X-ASSETS). Adopted the owner’s Outcome-Driven Working Instructions (0867874). The lead will pick the next phase per backlog and owner gates.
- 2026-12-13 lead: wave 6 merged and pushed to `dev` at `25916b0` (C3 `c3-lexical` and D6 `d6-evidence-cli`). Lead full non-live suite: 1,282 passed, 2 skipped, 12 live deselected. Recorded the provisional D6 `kb init` receipt decision pending owner confirmation. C3 orphan-row check remains integration-pending E1.
- 2026-12-13 lead (late): wave 7 F3 merged/pushed 3b1d60e; E1 WIP 9c7c473 on lane (test_authority_upgrade v4 expectation pending); peerhub 0.43.2 upgrade ordered by owner, blocked by other sessions' cx leases; session closed.
- 2026-12-13 lead: owner-approved peerhub HEAD installed and ag policy 10 probe passed. E1 merged and pushed at `55b8340` after owner-directed M2 revert. GitHub issue #1 tracks the M2 design pass.
