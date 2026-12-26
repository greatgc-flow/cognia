# Cognia session start

The workspace base rules apply (`AGENTS.md` one folder above the clone; [copy](ops/lead/workspace/AGENTS.md)). Use [Working Instructions](docs/WORKING-INSTRUCTIONS.md), COMMON and the relevant cases (usually A, plus C for data, sync or external operations).

- **Lead.** Start with State and Next steps in [Handoff](docs/HANDOFF.md). See the [lead guide](ops/lead/README.md) for restore and Working Instructions for dispatch and close.
- **Implementer.** Follow the brief, ownership and red/green rules below.
- **Reviewer.** Use the assigned revision and evidence. Follow Reply below.
- **Subagent, cx or ag.** Follow the assigned role. A subagent's launch prompt is its brief and names the role, goal, scope, checks and output.

Peers read only what the brief names, including named decision sections. Handoff is lead-only unless assigned. The immutable design package is normative. Use English for code, comments, docs and commits.

## Hard rules

- Only the owner-supplied scorer reads the sealed comparison set. Keep Keys, sealed material, real knowledge-base content and private files closed. Use invented data. In this public repository the lead may push, merge to `main` and release once the checks have passed; any other transfer outside this PC needs the owner's own approval, not relayed. Keep lead-only material, private identifiers and figures, and host paths out of public output.
- Never force-push or use bare `git stash`. Inspect deletion targets and delete by absolute path only. Stop only processes you started, by ID. Require explicit authority for pushes, posts, peer or provider calls, spawning, changes to settings or hooks, and extra write roots.
- Run a review after read-only preflight passes for its executable. A writable fallback needs a scoped brief grant and HEAD and status checks before and after.

- Follow the phase in the brief. Before implementation, the assigned runner observes the specified red cause. Stop on unexpected causes or setup errors. Implement minimally, run green, refactor and rerun. Explain test corrections and show red again for new behavior.
- Preserve requirement/test IDs (R, AT, X, I, G, C, O, MFX, UI, DTO, M-O). Name tests after their oracle, e.g. `test_ui02_rejects_malicious_url`.
- Edit only the paths your brief assigns. Lanes may own only `src/`, `tests/`, `static/` and `pyproject.toml`, or `README.md` when the brief assigns it. When a lane changes dependencies or the Python range, the lead refreshes and commits `uv.lock` (downloads only as authorized). `docs/design/package/`, `docs/DECISIONS.md`, `docs/HANDOFF.md`, `docs/WORKING-INSTRUCTIONS.md`, `AGENTS.md` and `src/cognia/contracts/` belong to the lead (propose contract changes in your reply); docs land as lead docs-only commits only after active lanes finish.
- Leave Git writes to the lead. No installs or downloads without authorization. Keep PROVISIONAL work within its gates and flag open decisions.
- No network in tests; deterministic fakes. Real-model or network tests carry `@pytest.mark.live` (skipped by default).
- Security: bind 127.0.0.1 only; no `trust_remote_code`, pickle loading or `shell=True`; validate user paths against registered roots; never log or return secrets.
- Dependencies: standard library first; runtime deps are in `pyproject.toml`; ask before adding one.
- Layering: `domain` and `contracts` import no adapters, web, SQL or network. Views/CLI/MCP call `application` use cases only. Lower layers (storage, retrieval, compiler, runtime, system, lab) import neither `application` nor the surfaces; only `testing` may import `testing`.

## Lane ownership

| Path | Lane |
|---|---|
| `src/cognia/contracts/` | lead |
| `src/cognia/domain/`, `src/cognia/storage/` | A authority/storage |
| `src/cognia/runtime/`, `src/cognia/system/`, `src/cognia/lab/artifacts/`, `src/cognia/lab/engines/` | B runtime |
| `src/cognia/compiler/`, `src/cognia/retrieval/`, `src/cognia/lab/datasets/`, `src/cognia/lab/experiments/` | C compiler/retrieval |
| `src/cognia/application/`, `src/cognia/web/`, `src/cognia/cli/`, `src/cognia/mcp/` | D surfaces |
| `tests/<mirror>/` | same lane as the code |

## Commands (Windows)

- Use `<CLONE>/.venv/Scripts/python.exe` with the absolute clone path; no leading `cd`, no `cmd /c`.
- Tests in a worktree: set `PYTHONPATH=<worktree>/src`, then `python -m pytest -q <worktree>/tests/<path> --rootdir <worktree>`. Default marker filter `-m "not live"`.
- Use a writable implementation ask for tests. Run focused tests by default. Run full or live checks only as assigned and authorized.

## Reply

Write the full result to the file the brief names and reply in at most 3 lines (`RESULT`, `ERROR`, `NEXT`). Where the brief or launcher sets another reply form (a phase report, a full review), follow it.

A task is done only with its result, its records and clean-up; name anything unfinished or left behind under `NEXT`. If a file or result your task depends on changes while you work, stop and report it.

Report files, exact commands, counts, red causes, test changes and contract proposals as applicable. Label evidence by runner, preserve failures and give reasons for `NOT_RUN`. Use COMMON §§6–7 for status and finding classes.

Start each review with `VERDICT: approve` or `VERDICT: changes`, then `SCORE: n/100`. Copy any supplied `REVIEW` binding above both lines. Approve from 91/100. Give all findings in one pass with severity, file and line, impact and fix. Explain each deduction. Re-review the delta and open findings. Flag missing context or scope changes.

## File and document discipline (owner rule, mandatory)

- One canonical file per purpose (`docs/HANDOFF.md` state, `docs/DECISIONS.md` decisions, this file rules). No duplicate plans, reviews, summaries, handoffs, policy or status files; a new agent, session, date or name is no reason to copy or delete.
- Never alter protected originals (`docs/design/package/`), fixed records, required history or provenance; work on linked derived copies.
- One writer per file per working copy; parallel work only in separate worktrees, integrated by the lead.
- Use authorized workspace `_pkg` scratch or the assigned worktree `VERDICT.md` for temporaries. Exception (owner 2026-12-13): private-storage (M2) test fixtures under `%LOCALAPPDATA%\cognia-tests\`, created per run and removed by the tests. Before moving or deleting anything, check unsaved or unsynced work, references, active tasks and retention; flag uncertain items and continue safe work.
- Reuse scoped approvals; never widen deletion, external-transfer or sharing authority. Never create per-wave or per-task scripts; use the generic tools with `lane.conf`.
- Change generated outputs through their sources; Git status or being generated never justifies deletion. Preserve release snapshots.
- Legal material (when relevant): keep evidence originals and fixed submitted/signed records; label working, redacted and converted copies; keep source identifiers.
