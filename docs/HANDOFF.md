# Cognia handoff (canonical progress record)

## Now

Now (2026-12-23, session 1222i): read `_pkg/briefs/resume-1222i.txt` (the NEXT ACTION line); the status of every package and lane is in `_pkg/plan/TRACKER.md`. Which provider new lanes use: `docs/WORKING-INSTRUCTIONS.md`, "Temporary rules". Merged: the audit fixes (1226 to 1230, 1232, 1233), read-only access for agents, CLI and web (1234), the import and freeze gate (1235), citations (1236), one comparable search order (1238), the staged-gathering checker (1242). In progress: set up and correct the knowledge base (1237), search by meaning in the service (1239), speed with 1,000 files (1240), one data folder, private folders, backup and folder add (1241), answers that agents can act on (1243). Real KB files are not read before the owner approves it.

## State (max 5 lines)

- Source of truth: `git status` and merge receipts. Each merge receipt names the last full non-live run; the numbers are in the tracker.
- Owner owes: OpenClaw Telegram and Slack tokens, the browser walkthrough time, the cc free reset (only the owner can redeem it; it expires 2026-12-25 16:59 KST). X-REVIEWER: peers substitute provisionally (DECISIONS.md 2026-12-21).
- Flow: `_pkg/tools/lane.conf`, `lane_go.sh`, `fix_round.sh`, `lane_reseat.sh`; tests run through `pt_shards.py` (parallel shards). Do not run a full suite while a reviewer starts: a CPU at 100% fails its start check. R=1 for tests and documents; R=2 for product code, stored data, security or data loss.
- Grants: reviewed lane merges to `dev` and push are approved; `main` needs owner approval. PROVISIONAL safety decisions stay synthetic-only.
- External canon: read and propose only (DECISIONS.md 2026-12-23). K5, I2a, I2, V1, V2 and D7 are stopped.

## Who reads what

| Role | Start | Work and checkpoints | Close |
|---|---|---|---|
| Lead | Now and State above, then the resume brief | `docs/WORKING-INSTRUCTIONS.md` (delivery gate, efficient delivery, temporary rules); tracker, "Checklist per package" | Update the tracker, Now and the resume brief. Record lessons and measured results, prepare the PeerHub issue, and follow the clean-up rule in Efficient delivery |
| Planner, scorer | The ask, the design files it names, the delivery gate in `docs/WORKING-INSTRUCTIONS.md` | The planner checks the package against `_pkg/tools/design_selfcheck.md`; an independent scorer applies the gate in one pass | Planner: requirements, analysis, design and plan. Scorer: the score, with a reason and a concrete fix per deduction |
| Implementer | The lane brief, `AGENTS.md` | COMMON and the relevant cases of `docs/WORKING-INSTRUCTIONS.md`; the phase and the tests that the brief names | Reply format in `AGENTS.md`; no Git writes |
| Reviewer | The review brief, `AGENTS.md` | COMMON and the relevant cases of `docs/WORKING-INSTRUCTIONS.md`; the exact revision and evidence in scope, realistic paths only | Reply format in `AGENTS.md`: verdict, severity, file:line, impact and fix, checks not run |

Every role can propose a rule or tool change in its reply. The lead decides within existing grants, updates the canonical rule or tool, and records it as Efficient delivery says.

## Older entries

Entries before 2026-12-23 (earlier Now and State lines, expired approvals) are in git: `git show 8a9ecbc:docs/HANDOFF.md`.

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
