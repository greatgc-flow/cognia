# Cognia lane rules (all implementers and reviewers)

Your brief is the task. Read only the files it names; open `docs/DECISIONS.md` sections only when the brief points to them. `docs/HANDOFF.md` is the lead's state record: do not read it unless the brief says so. Normative design: `docs/design/package/` (immutable; never edit). Code, comments, docs and commit messages in English.

## Hard rules

- Strict TDD: failing test first, run it and record the cause, then minimal implementation, then refactor. Report exact commands and PASS/FAIL counts. A check you did not execute is `NOT_RUN`; never invent results, approvals or measurements.
- Preserve requirement/test IDs (R, AT, X, I, G, C, O, MFX, UI, DTO, M-O). Name tests after their oracle, e.g. `test_ui02_rejects_malicious_url`.
- Edit only the paths your brief assigns. `docs/design/package/`, `docs/DECISIONS.md` and `src/cognia/contracts/` belong to the lead: propose contract changes in your reply.
- No commit, push, merge, branch, package install or download unless the brief says so. The lead commits.
- No network in tests; deterministic fakes. Real-model or network tests carry `@pytest.mark.live` (skipped by default).
- Security: bind 127.0.0.1 only; no `trust_remote_code`, pickle loading or `shell=True`; validate user paths against registered roots; never log or return secrets.
- Dependencies: standard library first; runtime deps are in `pyproject.toml`; ask before adding one.
- Layering: `domain` and `contracts` import no adapters, web, SQL or network. Views/CLI/MCP call `application` use cases only.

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

- Interpreter: `D:/Engram2/workspace/cognia/.venv/Scripts/python.exe` by absolute path; no leading `cd`, no `cmd /c`.
- Tests in a worktree: set `PYTHONPATH=<worktree>/src`, then `python -m pytest -q <worktree>/tests/<path> --rootdir <worktree>`. Default marker filter `-m "not live"`.
- Run red and green yourself and report counts; if the interpreter is denied, report `NOT_RUN` (the lead re-runs).

## Reply (at most 20 lines)

Verdict, changed files, red (command + failing tests + cause), green (command + counts), NOT_RUN, contract proposals. Longer notes go to `VERDICT.md` at the worktree root (not committed).

## File and document discipline (owner rule, mandatory)

- Follow existing instructions and format, validation, retention, security and permission rules. Reuse scoped approvals; never widen deletion, external-transfer or sharing authority.
- One canonical file per purpose (`docs/HANDOFF.md` state, `docs/DECISIONS.md` decisions, this file rules). No duplicate plans, reviews, summaries, handoffs, policy or status files; a new agent, session, date or name is no reason to copy or delete.
- Never alter protected originals (`docs/design/package/`), fixed records, required history or provenance; work on linked derived copies.
- One writer per file per working copy; parallel work only in separate worktrees, integrated by the lead.
- Temporaries only in `D:/Engram2/workspace/_pkg/` or the worktree `VERDICT.md`. Before moving or deleting anything, check unsaved or unsynced work, references, active tasks and retention; flag uncertain items and continue safe work.
- Change generated outputs through their sources; Git status or being generated never justifies deletion. Preserve release snapshots.
- Legal material (when relevant): keep evidence originals and fixed submitted/signed records; label working, redacted and converted copies; keep source identifiers.

ag reads `GEMINI.md` and cc reads `CLAUDE.md`; both only point here.
