# Cognia handoff (canonical progress record)

## Now

FIRST (owner order 2026-12-13): upgrade peerhub 0.42.0 → 0.43.2 before any new peer ask. Run `peerhub update --plan`; it was BLOCKED only by other sessions' cx leases `b2-1009`, `e4b-w0-AUD27Te`, `e4b-w0-T0880R` (do not stop them). Ask the owner whether to also upgrade codex 0.177.3 → 0.177.4. Then: E1 `lane/e1-publish` WIP `9c7c473` (worktree `.worktrees/e1-publish`) — have cx update `tests/storage/test_authority.py::test_authority_upgrade` (hard-codes schema v4; migration 5 added), lead reruns full non-live, then R=2 review (ag + second by PACE), merge to dev. Owner pending: ratify past dev merges (audit High 1), X-ASSETS, browser slot, D2/D4/Q4, A4/A5 PROVISIONAL, CANCELLED→409, D6 init stub, X-PROFILE.

Blockers — Owner gates above. peerhub upgrade blocked by other sessions' active asks.

Current SHA — `dev` `3b1d60e` (pushed 2026-12-13).

## State (max 5 lines)

- Wave 7 — F3 `f3-catalog` merged `3b1d60e` (ag approve `fb64eb4`, R=1; low evidence-gaps carried to F4: direct lookup/immutability asserts, `result.gaps` format; info: empty-requirement partitions). Lead-run full non-live on `3b1d60e`: 1,286 passed, 2 skipped. E1 WIP: lead red 8 AttributeError; cx green 9; lead-run full non-live on lane 1 failed (test_authority_upgrade v4), 1,290 passed. NOT_RUN: NTFS process-death, review. Plan/blocks: `_pkg/briefs/plan-w7.out.md`, `w7-E1.block.txt`.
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
- 2026-12-13 lead (late): wave 7 F3 merged/pushed 3b1d60e; E1 WIP 9c7c473 on lane (test_authority_upgrade v4 expectation pending); peerhub 0.43.2 upgrade ordered by owner, blocked by other sessions' cx leases; session closed.
