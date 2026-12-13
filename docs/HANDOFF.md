# Cognia handoff (canonical progress record)

## Now

Wave 6 merged and pushed to `dev` at `25916b0`. Next: the lead picks wave 7 from the plan (E1 depends on C3) or waits on owner gates. Owner pending: ratify past dev merges (audit High 1), X-ASSETS, browser slot, D2/D4/Q4, A4/A5 PROVISIONAL.

Blockers — Owner gates remain X-ASSETS pins, a manual browser slot, authorization for D2/D4/Q4 changes, and A4/A5 PROVISIONAL confirmations. The peerhub 0.43.0 upgrade is BLOCKED by active asks in session e4b and this session.

Current SHA — `dev` `25916b0` (pushed 2026-12-13).

## State (max 5 lines)

- Wave 6 — C3 `c3-lexical` (`ab1dbea`, ag approve `24cc739`, R=1, orphan-row follow-up integration-pending E1) and D6 `d6-evidence-cli` (`25916b0`, ag approve `d4e74cf` + fix1 delta `0f2a97f`). Lead-run full non-live suite on `25916b0`: 1,282 passed, 2 skipped, 12 live deselected. NOT_RUN: live, pyright, browser.
- Environment/upstream — In the cx sandbox, pytest dirs created with mode `0o700` (Python 3.12 Windows ACL, OWNER RIGHTS only) can be unlistable. Do not set `--basetemp` or `PYTEST_ADDOPTS`. The lead runs tests outside the sandbox if setup errors recur.
- D5 merged after review and the owner-directed fix. Browser/JS and four-arm parity (X-ASSETS) remain NOT_RUN.
- Owner Outcome-Driven Working Instructions adopted (`docs/WORKING-INSTRUCTIONS.md`, `0867874`, AGENTS.md hard rule). Process audit complete. The session grant covers reviewed lane merges to `dev` and push. A merge to `main` requires owner approval. PROVISIONAL safety decisions on dev are restricted to synthetic use.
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
- 2026-12-13 lead: D5 merged and pushed to `dev` at `08472b1` after review and the owner-directed one-line fix. The second review used a fresh cx session with limited independence. Recorded the provisional CANCELLED HTTP 409 mapping pending owner confirmation. cx full non-live suite: 1,245 passed, 2 skipped, 0 failed. NOT_RUN: 12 live, browser/JS, four-arm parity (X-ASSETS). Adopted the owner’s Outcome-Driven Working Instructions (0867874). The lead will pick the next phase per backlog and owner gates.
- 2026-12-13 lead: wave 6 merged and pushed to `dev` at `25916b0` (C3 `c3-lexical` and D6 `d6-evidence-cli`). Lead full non-live suite: 1,282 passed, 2 skipped, 12 live deselected. Recorded the provisional D6 `kb init` receipt decision pending owner confirmation. C3 orphan-row check remains integration-pending E1.
