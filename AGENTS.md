# Cognia lane rules (all implementers and reviewers)

Read `docs/HANDOFF.md` (current state) and `docs/DECISIONS.md` first. Normative design: `docs/design/package/` (immutable; never edit). Code, comments, docs and commit messages in English.

## Hard rules

- Strict TDD: write the failing test first, run it and record the failure cause, then the minimal implementation, then refactor. Report the exact commands and PASS/FAIL counts. A check you did not execute is `NOT_RUN`; never invent results, approvals or measurements.
- Preserve every requirement/test ID (R, AT, X, I, G, C, O, MFX, UI, DTO, M-O). Name tests after the oracle they cover, e.g. `test_ui02_rejects_malicious_url`, `test_mfx13_...`.
- Edit only the files and directories your brief assigns. Do not touch `docs/design/package/`, `docs/DECISIONS.md`, `src/cognia/contracts/` (contract owner = lead) unless the brief says so; propose contract changes in your reply instead.
- Do not commit, push, merge, create branches, install packages or download anything unless the brief says so. The lead commits.
- No network in tests. Tests use deterministic fakes; real-model or network tests carry `@pytest.mark.live` and are skipped by default.
- Security: bind 127.0.0.1 only; no `trust_remote_code`, no pickle loading, no shell=True, no path from user input without validation against registered roots; never log or return secrets (HF tokens).
- Dependencies: standard library first; allowed runtime deps are listed in `pyproject.toml`. Ask before adding one.
- Layering: `domain` and `contracts` import no adapters, web, SQL or network. Views/CLI/MCP call `application` use cases only.

## Layout and lane ownership

| Path | Lane |
|---|---|
| `src/cognia/contracts/` | lead (contract owner) |
| `src/cognia/domain/`, `src/cognia/storage/` | A authority/storage |
| `src/cognia/runtime/`, `src/cognia/system/`, `src/cognia/lab/artifacts/`, `src/cognia/lab/engines/` | B runtime/scheduler, Q1 |
| `src/cognia/compiler/`, `src/cognia/retrieval/`, `src/cognia/lab/datasets/`, `src/cognia/lab/experiments/` | C compiler/retrieval, Q2 |
| `src/cognia/application/`, `src/cognia/web/`, `src/cognia/cli/`, `src/cognia/mcp/` | D surfaces/security/ops, Q3 |
| `tests/<lane path mirror>/` | same lane as the code |

## Commands

- Venv: `D:/Engram2/workspace/cognia/.venv/Scripts/python.exe` (created by the lead with uv).
- Tests: `.venv/Scripts/python.exe -m pytest -q tests/<path>`; full suite `-m "not live"` is the default marker filter.

## Reply format (at most 20 lines)

Verdict, changed files, red evidence (command + failing test names), green evidence (command + counts), NOT_RUN checks, proposed contract changes. Put longer notes in `VERDICT.md` at the worktree root (not committed).

## File and document discipline (owner rule, mandatory)

Common:
- Obey existing instructions and format/validation/retention/security/permission rules. Reuse scoped approvals; never expand deletion, external-transfer or sharing authority.
- Inspect material proportionately; reuse suitable editable files and the canonical source per purpose (`docs/HANDOFF.md` state, `docs/DECISIONS.md` decisions, this file rules). No duplicate plans/reviews/summaries/handoffs; agent/session/date/version/name changes alone justify neither duplication nor disposal.
- Preserve protected originals and fixed records (`docs/design/package/`), required history, unique content and provenance; change protected material only through linked derived copies.
- One writer per file per working copy; parallel edits only in separate worktrees, integrated by the lead. Review through existing channels (reply / `VERDICT.md`); do not add policy or status files.
- Handoffs only when needed (goals, decisions, status, references, blockers, next actions, constraints) in `docs/HANDOFF.md`, with one copyable resume line.
- Temporaries only in designated locations (`D:/Engram2/workspace/_pkg/`, worktree `VERDICT.md`); remove only confirmed-unneeded temporaries; flag uncertain items and continue independent safe work.
- Before moves/deletions check unsaved/unsynced work, unmanaged data, references, active tasks and retention; verify affected results.

Coding:
- Needed source/tests/migrations/fixtures/lockfiles/config/entry points, branches/worktrees and artifacts are allowed. Preserve release snapshots; live code/docs stay editable.
- Maintain generated outputs via their sources/generators; check uncommitted/untracked/ignored Git data. Generation or Git status alone never justifies disposal.

Legal (when relevant): preserve evidence originals and fixed received/submitted/signed/approved records; distinguish working/redacted/submitted/converted copies; keep source links/identifiers; separate documents only when purpose/recipient/stage/format/retention requires.

## Onboarding (all peers)

cx and cc read this file; ag reads `GEMINI.md`, cc reads `CLAUDE.md`, both of which only point here. A lane brief carries only the task, assigned paths, test command and reply format; everything else is in this file. Windows: run Python by absolute path, no leading `cd`, no `cmd /c`.
