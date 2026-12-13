# Cognia handoff (canonical progress record)

## Now

Waves 1-2 merged; wave 3: Q3, D3 merged (ag approve); dev full 1074 passed / 2 skipped, pushed. Status + KST schedule: `_pkg/plan/STATUS_SCHEDULE_20261213.md` (cx, derived from PLAN_DETAILED). A3 caller obligations deferred to T3/A4 (author_id == authenticated submitter; policy_epoch == current).
Now (all in background, outputs in `_pkg/briefs/`): (1) A2b, B6 (R=2): ag approve, fable changes -> cx fixed (green 15 / 23, committed on lanes) -> fable delta `rev-<lane>-delta.fable.out.md` -> merge, full suite, push. (2) Wave 4: Q4 `lane/q4-baseline`, D4 `lane/d4-lab-cli` phase 1 (`w4-<suffix>.p1.out.md`; manifest format frozen in the blocks) -> red -> `_pkg/tools/w4_p2.sh` -> green -> ag review -> merge. A4: cx design pass `a4-design.out.md` -> lead appends decision to `w4-A4.block.txt` -> dispatch after A2b merge. F1 after B6 merge. Peers run red/green themselves (pytest tmp_path denied in cx sandbox: scratch fixture workaround). Lead: delegate only, minimal tokens.

## State (max 5 lines)

- `dev` 91955da 2026-12-13: waves 1-2 merged, hatchling dev dep (1064 passed / 2 skipped), lean AGENTS.md; lab ERROR_CODES += DUPLICATE_CASE, SAMPLE_MISMATCH, UNPINNED, UNSUPPORTED_FORMAT, INVALID_MAPPING, SPLIT_MISSING (lead decision 5354262; HTTP status rows deferred to surface wiring). Deferred: B4 duplicate-parent and over-supplied required_batches semantics; D1b read_preview ERROR status vs LabError and private `_classify` import; A2 `migrate` needs a dedicated connection (authorizer replaced; lead decision, no readback API).
- Owner 2026-12-13: confirmed DTO-01..08 + A1 freeze (DECISIONS 4b49c7e, 18 codes); deferred Playwright and cuda12 pin; approved peerhub 0.43.0 upgrade when no asks run (blocked so far by another session's ask).
- Env fixed 2026-12-13 (owner approved): Users:RX on the venv base interpreter (cx can run tests; verify on Q3 phase 2), stale mdflow editable removed from `_sys/env/venv`, 17 merged worktrees and lane branches removed. 2 symlink tests skip without Windows Developer Mode.
- Open: E0 F5 (capture signature pins) optional; ~/.gemini/GEMINI.md "Keep identical in" comment still names D:/Engram1 paths (codex/claude global copies absent under D:/Engram2/.engram).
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
