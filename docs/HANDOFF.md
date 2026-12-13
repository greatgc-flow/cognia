# Cognia handoff (canonical progress record)

## Now

Wave 1 merged (Q1 ag; B4, D1b fable; A2 R=2 fable + ag + cx delta). Wave 2: Q2 merged (dev 807f09f, full 972 passed, pushed). Open (all cx-authored, worktrees off dev):
- B5 `lane/b5-leases` (safety, R=2): fable approve, minors fixed (red 5 -> green 15, live 1). ag review 2 queued after the ag G-7D reset (`_pkg/briefs/rev-b5-leases.ag.log`, EXIT= when done) -> merge.
- D2 `lane/d2-compare`: fable approve; cx fixing minors (`_pkg/briefs/fix-d2.md` -> `fix-d2.out.md`). Lead: red (stash src) -> green -> commit -> merge.
- A3 `lane/a3-review` (security, R=2): fable VERDICT changes (4 Major: author_id and approval fields unsigned, decision unchecked, no float/key validation). Lead decisions in `_pkg/briefs/fix-a3.md` (approval digest domain `cognia.approval.v1`, NOT_APPROVED, REVOKED, NONCANONICAL, UNKNOWN_PARENT); cx fixing -> lead red/green -> re-review fable (delta) + ag (`rev-a3-review.ag.md` must be regenerated with `_pkg/tools/rev_brief.sh`) -> merge.
After all three: full suite, push, then wave 3 per PLAN_DETAILED L3. Per-lane flow: `_pkg/tools/w2_dispatch.sh WP suffix` (phase 1) -> `w2_red.sh` (lead red) -> `w2_p2.sh` (phase 2) -> lead green + commit -> `rev_brief.sh` + one review -> fix -> merge `--no-ff` -> full suite -> push. Resume: read this, then the newest `_pkg/briefs/w2-*.out.md`.

## State (max 5 lines)

- `dev` bb962f5 2026-12-13: wave 1 merged; lab ERROR_CODES += DUPLICATE_CASE, SAMPLE_MISMATCH, UNPINNED, UNSUPPORTED_FORMAT, INVALID_MAPPING, SPLIT_MISSING (lead decision 5354262; HTTP status rows deferred to surface wiring). Deferred: B4 duplicate-parent and over-supplied required_batches semantics; D1b read_preview ERROR status vs LabError and private `_classify` import; A2 `migrate` needs a dedicated connection (authorizer replaced; lead decision, no readback API).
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
