# Cognia lane rules (all implementers and reviewers)

Your brief is the task; a subagent's task is the prompt that launched it. Read only the files it names; open `docs/DECISIONS.md` sections only when the brief points to them. `docs/HANDOFF.md` is the lead's state record: do not read it unless the brief says so (the lead session starts there). Normative design: `docs/design/package/` (immutable; never edit). Code, comments, docs and commit messages in English.

## Hard rules

- Hard limits, whatever the brief omits: never open the owner's key folder (`Keys` in the workspace root); never open or inspect the sealed comparison set or its answers (only the owner-supplied scorer reads them); no real knowledge-base files or private documents (invented data only); no merge to `main`, no release and no transfer outside this PC without the owner's approval (the repository is public).
- Apply `docs/WORKING-INSTRUCTIONS.md` COMMON and the relevant cases. Use COMMON §§6–7 for status words and finding classes. Cognia normally uses CASE A and adds CASE C for data, sync or external operations.

- Follow the phase in the brief. Before implementation, the assigned runner observes the specified red cause. Stop on unexpected causes or setup errors. Implement minimally, run green, refactor and rerun. Explain test corrections and show red again for new behavior.
- Preserve requirement/test IDs (R, AT, X, I, G, C, O, MFX, UI, DTO, M-O). Name tests after their oracle, e.g. `test_ui02_rejects_malicious_url`.
- Edit only the paths your brief assigns. Lanes may own only `src/`, `tests/`, `static/` and `pyproject.toml`, or `README.md` when the brief assigns it. When a lane changes dependencies or the Python range, the lead refreshes and commits `uv.lock` (downloads only as authorized). `docs/design/package/`, `docs/DECISIONS.md`, `docs/HANDOFF.md`, `docs/WORKING-INSTRUCTIONS.md`, `AGENTS.md` and `src/cognia/contracts/` belong to the lead (propose contract changes in your reply); docs land as lead docs-only commits only after active lanes finish.
- Leave Git writes to the lead. No installs or downloads without authorization. Keep PROVISIONAL work within stated gates and flag unresolved decisions.
- Review briefs block only on realistic paths in the approved threat model. Record exotic races, crash windows and hostile-local-admin/writer cases as follow-ups, not blockers.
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

- Interpreter: `D:/Engram2/workspace/cognia/.venv/Scripts/python.exe` by absolute path; no leading `cd`, no `cmd /c`.
- Tests in a worktree: set `PYTHONPATH=<worktree>/src`, then `python -m pytest -q <worktree>/tests/<path> --rootdir <worktree>`. Default marker filter `-m "not live"`.
- Use a writable implementation ask for tests. Run focused tests by default. Run full or live checks only as assigned and authorized.
- Lead orchestration uses generic scripts driven by `_pkg/tools/lane.conf` (`fix_round.sh` for fix rounds, `ask_doc.sh` for design asks); never create per-wave or per-task scripts.

## Reply

Write the full result to the file the brief names and reply in at most 3 lines (`RESULT`, `ERROR`, `NEXT`). Where the brief or launcher sets another reply form (a phase report, a full review), follow it.

A task is done only with its result, its records and clean-up; name anything unfinished or left behind under `NEXT`. If a file or result your task depends on changes while you work, stop and report it.

The result gives verdict, files, exact commands, counts, red causes, test changes and contract proposals. Label reported evidence by runner. List unexecuted checks as `NOT_RUN` with reasons. Preserve actual failures. Use the assigned report path for longer notes.

Review independently against the supplied scope and revision. Report severity, file:line, impact and fix. Line 1 of a review is `VERDICT approve` or `VERDICT changes` (below a `REVIEW` header when the brief supplies one). A review of a finished result adds `SCORE n/100` on the next line, with a reason and fix for each deduction, all in one pass; approve needs 91 or more. For re-review, check the delta and unresolved findings. Flag missing context or a scope change.

## File and document discipline (owner rule, mandatory)

- Follow existing instructions and format, validation, retention, security and permission rules. Reuse scoped approvals; never widen deletion, external-transfer or sharing authority.
- One canonical file per purpose (`docs/HANDOFF.md` state, `docs/DECISIONS.md` decisions, this file rules). No duplicate plans, reviews, summaries, handoffs, policy or status files; a new agent, session, date or name is no reason to copy or delete.
- Never alter protected originals (`docs/design/package/`), fixed records, required history or provenance; work on linked derived copies.
- One writer per file per working copy; parallel work only in separate worktrees, integrated by the lead.
- Temporaries only in `D:/Engram2/workspace/_pkg/` or the worktree `VERDICT.md`. Exception (owner 2026-12-13): private-storage (M2) test fixtures under `%LOCALAPPDATA%\cognia-tests\`, created per run and removed by the tests. Before moving or deleting anything, check unsaved or unsynced work, references, active tasks and retention; flag uncertain items and continue safe work.
- Change generated outputs through their sources; Git status or being generated never justifies deletion. Preserve release snapshots.
- Legal material (when relevant): keep evidence originals and fixed submitted/signed records; label working, redacted and converted copies; keep source identifiers.

ag reads `GEMINI.md` and cc reads `CLAUDE.md`; both only point here.
