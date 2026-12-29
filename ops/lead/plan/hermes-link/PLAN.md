Slice A lives in [../hermes-reader/PLAN.md](../hermes-reader/PLAN.md) and is the only part being built.
The rest of this folder is a draft for later slices (launcher and runtime; live runs after Q10) and is not approved.
No lane of this folder is dispatched.

# Plan

| Item | Status |
|---|---|
| Owner scope | 2026-12-28, see [requirements](REQUIREMENTS.md) |
| Cognia baseline | v1.0 reader merged and synthetic-only. Wave 1231 lanes N, C, C2 and C3 remain on hold. The first Cognia release excludes the link. |
| Hermes baseline | H2 repeat passed with the three-search instruction on invented text. Locked-profile and snapshot integration checks are `NOT_RUN`. |
| Export readiness | Real checks are `NOT_RUN`. The draft cross-reference finding blocks the first candidate pending correction and a fresh check including personal entries. |
| This package | Scores, findings and decisions are in the [record](STEP9-PREP.md#offline-fix-2026-12-30). The offline lanes HL0B to HL4 are complete here and wait for their look. The live part is an [open design](DESIGN.md#open-part-live-runs). Live runs, real export and real connection are `NOT_RUN`. See [analysis](ANALYSIS.md) and [design](DESIGN.md). |

## Owner questions

Now:

- **Q9. Does the knowledge-base side take on the exporter (HL1)?** Recommend yes. It buys an offline comparison of the format with files from an independent exporter, not a live run with them. A no leaves out HL1 and HL6; the trial runs without them, and there is no real export.
- **Q10. May agents start Windows Sandbox on this PC for live runs with invented text, and are the clauses marked `P` in [REQUIREMENTS](REQUIREMENTS.md) agreed?** Recommend yes. It needs no administrator, password or change of a setting. A yes starts nothing by itself: the live part is then designed to the end, checked on its own, and begins with S0, which can end it. To know before answering:
  - A Sandbox window is open for up to two hours per run. The local model runs on the PC beside it, needs about 28 GiB of free commit (currently recorded headroom on this PC is about 20 GiB free commit, a shortfall of about 8 GiB), and gets its requests through files. Both it and the program that reads these files run with the rights of the account. The [draft](archive/LIVE-DRAFT-2026-12-30.md) says what that exposes.
  - From inside, two folders of the workspace can be written. Drives, network, clipboard, microphone and camera of the PC are switched off for it; network, folders and drives are measured, the others rest on the setting. Protected Client stays as configured unless Q10 expressly authorizes a full S0 retry with that setting changed.
  - Memory of Sandbox and model can reach the pagefile, as with any program. The text is invented. The settings of the PC are not read and nothing is claimed about them. No name lookup can leave the Sandbox if its network is off; this says nothing about the PC.
  - Files and possible traces of a run stay on the PC after the Sandbox has closed, until they are removed. A result names exactly what was tested. Real text stays refused.
  - A no: only the offline lanes are built, HL5 is not, and there is no live run.

At the gate for real text:

- **Q1. Which small first batch and local recipient should start the rollout?** Recommend a small explicit allowlist inside the allowed grades first, then a full snapshot across them after the first batch passes. Decide both steps together and bind them to the named local profile.
- **Q2. Which withdrawal operator and recovery procedure are approved?** Recommend the steps of DESIGN, Replacement, with one named operator who closes the link before the exporter completes a withdrawal, and verifies that old data is gone before restoring service.
- **Q4. May the named operator export and may Hermes connect under the two-step rollout?** Recommend separate export and connection grants covering both steps, in the order of Owner gate 4 and 5.

The exporter settles the four open points of the request (`_pkg/briefs/w9-hermes-exporter.request.md`, section 1) in HL1. Until settled, the affected content stays withheld and any failing audit stops the batch.

## Ordered lanes

Each lane is gated on its own: its block has passed a review with 91/100 or more, its [call seams](DESIGN.md#call-seams) are fixed, its predecessors are merged, and it needs nothing from the open part. The score of one lane does not wait for another. All offline tests run with the approved local interpreter with bytecode writes disabled (`python -I -B -m pytest`), per-test disposable roots and runtime copies (`tmp_path`), and cleanup of own processes and files including on deliberate failure — with invented text only, no administrator right, no setting change, no package install or download, no Hermes, no model and no Sandbox. Ordinary shared loads and the evidence CLI (`canon_snapshot.py`) are scoped to their `NOT_SYNTHETIC` false-header refusal; R4f is scoped to supported link data paths. Control and fixture checks are recorded separately from product evidence, and offline product evidence is planned until each check runs. A lane that finds a conflict with the code reports it. Measured values that the open part may still change (snapshot cap, times) are plain constants, so a change does not touch a lane's design.

A release candidate built after HL2 or HL3 gets the release checks again, because `canon_snapshot.py` and `_windows_job.py` are shipped.

This table is the only statement of the order. Before a Ready line is written, the lead builds the block of that lane anew from this scored text, takes as base the commit that has the predecessors of the lane merged, and lets the lane tool compare the owned files with it. Older blocks and launch lines are void.

Ready HL0: score 93, base 932e4ed, carried
Ready HL0B: score OPEN, base 2e14ca6, carried hermes-contract

| Lane | Starts after | Can run beside | Needs the owner |
|---|---|---|---|
| HL0 | none | merged | no |
| HL0B | HL0 | HL1 | no |
| HL2 | HL0B | HL3, HL3B | no |
| HL3 | HL0B | HL2, HL3B | no |
| HL3B | HL0B | HL2, HL3 | no |
| HL4 | HL2, HL3, HL3B | HL6 | no |
| HL1 | the request to the maintainer | all | Q9 |
| HL6 | HL1, HL2 | HL3, HL3B, HL4 | Q9, through HL1 |
| HL5 | HL4, and the open design passed | HL6 | Q10 |

The words of the lane tables are explained in [REQUIREMENTS](REQUIREMENTS.md). A number that is missing in a table was withdrawn and is not used again.

### Lane HL0: contract (merged)

This block is the record of the merged lane. HL0B changes what is no longer true in it: the parameter `real`, the variants of `HERMES_SETTINGS`, the paths below `runtime/`, the fields of `launch.json` and the planted `setup.ps1`.

| Item | Content |
|---|---|
| Owned | `tests/fixtures/hermes_link/__init__.py`, `tests/fixtures/hermes_link/contract.py`, `tests/integration/__init__.py`, `tests/integration/test_hermes_link_contract.py`, `pyproject.toml` |
| Work | The invented contract that the later lanes test against, and the wheel exclusion `exclude = ["hermes_link*"]` in the wheel target. |
| Contract symbols | From DESIGN, word for word: `LIMITS`, `FILES` (path to field names), `CODES`, `SERVER_EXIT`, `OUTCOMES`, `HERMES_SETTINGS`, `HERMES_ARGS`, `HERMES_ENV`, `INSTRUCTION`, `HERMES_OUTPUT` (the two example lines). Code: `build_export(folder, name, synthetic)` writes a candidate folder with export, allowlist and handoff for `A` or `B` (B withdraws one entry of A), built with `write_export` and `write_allowlist` of `tests/retrieval/canon_fixtures.py`, because stored files could change bytes at a Git checkout. `build_record(folder, real=False)` gives the matching enabled record, `profile_digest(folder)` the digest of DESIGN. `check_answer(reply, evidence)` is the independent oracle for outcomes. Data: `QUERIES`, a list of (query, label, line) with the line counted by hand, for queries in English, Korean and both scripts mixed, and for lines before and after a blank line and a CRLF line. The words of a query stand together only on its line. Export A holds all these lines. `REPLY_CASES`, a list of (name, reply, evidence lines, outcome): at least one per outcome, a citation one line off, and a call that was refused beside a good search, which still gives an answer. Allowlists are written for recipient `local`. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL0-1 | R11a | Export and admission 5 | `test_wheel_excludes_link_files` | files are in the wheel | An offline wheel of an invented tree, built with the project’s settings, has none of: a flat `retrieval/hermes_link_probe.py`, and `__init__.py`, `launcher.py` and `setup.ps1` in a nested `system/hermes_link/`. All four are present without the exclusion, and a normal module stays. |
| HL0-2 | R11a | Export and admission 5 | `test_shipped_modules_import_no_link_module` | control | No module outside the pattern imports one inside it; an invented bad import is found. |
| HL0-3 | R9e | Answer handling | `test_oracle_rejects_wrong_citation` | stub accepts | A citation that is absent from the evidence, one line off, or missing gives `REJECTED`. |
| HL0-4 | R9c, R9d | Answer handling | `test_oracle_outcomes` | stub returns nothing | `check_answer` gives the hand-written outcome of every entry in `REPLY_CASES`, including `NOT FOUND` without a search, which is a link error. |
| HL0-5 | R4a | Export and admission 4 | `test_exports_fit_the_current_reader` | builder missing | `load_snapshot` reads A and B with `synthetic: true` and refuses both with `NOT_SYNTHETIC` otherwise. Both allowlists load for recipient `local` and are refused for `cloud`. The digests in the handoff match the files. In A, read back from the file, every entry of `QUERIES` has its words on the named line and together on no other. |

### Lane HL0B: contract, shared schema and invented sets

HL0 is merged (`2e14ca6`) and still describes the kit. All later lanes test against this contract, use its shared offline schema/verifiers, and admit only these sets, so this lane comes first. It is the one owner of the check for invented text, the offline runtime verifier, verified profile bytes, and canonical record/handoff binding. It holds nothing of the open part: no relay, Sandbox, package, host folder, report or real model.

| Item | Content |
|---|---|
| Owned | `tests/fixtures/hermes_link/contract.py`, `tests/integration/test_hermes_link_contract.py`, `src/cognia/system/hermes_link/__init__.py`, `src/cognia/system/hermes_link/schema.py`, `src/cognia/system/hermes_link/invented.py`, `tests/system/test_hermes_link_schema.py`, `tests/system/test_hermes_link_invented.py` |
| Work, contract changed | `FILES`, `LIMITS` and `CODES` become exactly those of DESIGN, Shared files and codes: `control/host.json`, the fields `real` and `batch`, the kit's codes and the group `real_only` go; `control/root.json`, `set`, `model_started`, `NOT_INVENTED`, `OUTSIDE_SANDBOX`, `NOT_CLOSED`, `RUNTIME_INVALID`, `SESSION_INVALID`, `SERVER_ENDED_EARLY`, `MAX_META_BYTES`, `MAX_AUX_BYTES` and `SERVER_EXIT_GRACE_SECONDS` come; `work/cases.json` becomes `export/cases.json`; `launch.json` has `runtime` and `port`. `REPLY_CASES` uses `PROFILE_CHANGED` for `FIREWALL_OFF`. `HERMES_SETTINGS`, `HERMES_ARGS` and `HERMES_ENV` take `<RUNTIME>`; `HERMES_VARIANTS` and its two placeholders go, `streaming: false` is fixed. `build_record` loses `real` and gets `set`; add `build_disabled_record(profile_sha256, floor=0)`. `build_export` also writes `cases.json`. The tests of HL0 follow these changes. |
| Work, contract new | `CASES` for A and B; `COMMANDS`, the options of every command of DESIGN; `ENDPOINT_ARGS`; `TOOL_RESULTS`, the fields of the three results; `SET_DIGESTS`, the SHA-256 of the four files of `A-full` and of `cases` as fixed values (frozen after a separately reviewed reference build). `build_foreign(folder, header)`: an export with one other sentence whose digests, handoff and record all match, with `synthetic` as given. `build_runtime(folder, hermes_main, endpoint=None)`: builds the offline stand-in runtime in `folder` by copying the base interpreter (`sys._base_executable` / `sys.base_prefix`, never a venv redirector) and its required runtime DLLs/stdlib into `python/` and `hermes_python/`, writing explicit `._pth` files naming only approved offline import roots (base stdlib/DLLs, repo `src`, `<runtime>/hermes` for `hermes_python`, and optional endpoint override dir ahead of `src` for `python`) with NO `import site` (excluding site startup hooks and any installed Hermes), writing `hermes/hermes_cli/main.py` (and optional override `cognia/system/hermes_link/stand_in.py`), and writing `runtime.json` with `mode: "offline_stand_in"` and the exact SHA-256 identities of both interpreters, `._pth` files and fixture scripts. If copying the base interpreter fails, raise a fixture error immediately instead of falling back to an installed interpreter. |
| Work, product | `invented.py` with `build` and `is_invented` for the four sets of DESIGN, Invented text. `__init__.py` with `Refused` (and re-exports). `schema.py` with `MAX_SNAPSHOT_BYTES`, `MAX_META_BYTES`, `MAX_AUX_BYTES`, `read_bounded_file`, `profile_digest`, `read_verified_profile`, `verify_runtime`, `make_disabled_record`, `validate_record`, `validate_handoff`, and `check_binding` (DESIGN, Call seams & Shared files and codes). Standard library only. The texts of A and B stand in the contract too, as the independent copy. |
| Repository limits | `system` imports no application or surface; `application` may import `system`. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL0B-1 | R8b, R12b | Shared files and codes | `test_contract_names_what_the_trial_has` | `control/host.json` and the codes of the kit are still there | Fixture check: paths and fields of `FILES`, limits of `LIMITS`, groups and codes of `CODES`, `COMMANDS` and `TOOL_RESULTS` equal lists written by hand in the test from DESIGN; one name more or less fails. Every code in `REPLY_CASES` stands in `CODES`, and the reply case that had `FIREWALL_OFF` gives the hand-written outcome `LINK ERROR`. |
| HL0B-2 | R11a | Export and admission 5 | `test_wheel_excludes_link_files` | control on merged `pyproject.toml`, with a nested `asset.bin` in place of `setup.ps1` | Green-only control made falsifiable by its exclusion-off subcase: all four link files are present without the exclusion and absent with it, while a normal module stays. |
| HL0B-3 | R4f | Invented text | `test_sets_are_the_reviewed_ones` | module missing | Two builds in two processes with other hash seeds, working folders and environments give equal bytes; A and B equal the independent exports and cases of the contract byte by byte; `A-full` and `cases` equal the fixed digests of `SET_DIGESTS` (frozen after a separately reviewed reference build). Mutating one word in a copy of the module imported as the effective `invented` module causes the comparison to fail. Public functions take only `(name)` / `(name, files)`. |
| HL0B-4 | R4f | Invented text | `test_only_a_built_set_is_invented` | module missing | Each of the four sets passes. Refused are: `build_foreign` with `synthetic` true and false, one changed byte in each file in turn, A under the name B, a missing file, an extra file, an unknown name and a path as name. |
| HL0B-5 | R4c, R4d | Export and admission 4 | `test_sets_fit_the_current_reader` | module missing | The present `load_snapshot` reads all four, with allowlists for `local` that name exactly the entries, and the export numbers are those of DESIGN. `A-full` is within the cap and less than 64 KiB below it. |
| HL0B-6 | R8e, R9b, R9c | Invented text | `test_cases_can_be_answered_from_their_set` | module missing | Fixture check: the set `cases` has six misses, five controls and three injections, with Korean in a miss and in a control. For A, B and `cases`: the quoted words of each answerable question and expected words stand on the cited line, and for every miss the quoted search terms match no line under normalized AND-term and Korean prefix/particle matching. |
| HL0B-7 | R8c, R8d | Call seams, One way to start a program | `test_stand_in_runtime_runs_only_its_own_script` | helper and functions missing | Fixture/helper check (does not prove production launch authority): both copied interpreters of `build_runtime` report an OS process image and `sys.executable` inside `<runtime>` (not a venv redirector or system Python) and load `cognia`, `mcp`, `hermes_cli.main` and `cognia.system.hermes_link.stand_in` (both normal and endpoint-override modes) from the expected `__file__` origins, even with a planted installed-looking `hermes_cli` and `sitecustomize.py` on a site path. A simulated base-interpreter copy failure raises a fixture error without falling back. `profile_digest` equals the contract's on three invented files and changes with each; `str(Refused("BUSY")) == "BUSY"`. |
| HL0B-8 | R4b, R4e, R7a, R8b, R8c | Shared files and codes, Call seams | `test_schema_record_binding_profile_and_runtime_checks` | `schema.py` missing | Product helper check: `make_disabled_record` and `validate_record` enforce the canonical initial disabled record, nonempty enabled fields, `floor >= export_number`, strict bool/int types, no BOM/duplicate/unknown keys (`RECORD_INVALID`); `validate_handoff` and `check_binding` reject type-valid but mismatched `export_number`, `policy_revision`, `commit`, `audit_receipt_sha256` or file digests (`EXPORT_MISMATCH`); `read_bounded_file` enforces size caps before allocation and rejects reparse points/non-regular files (`ROOT_UNSAFE`); `read_verified_profile` returns immutable verified bytes and rejects digest/schema mismatches (`PROFILE_CHANGED`); `verify_runtime` accepts `build_runtime`'s output and rejects wrong trees, venv/site hooks, missing/tampered `runtime.json`, tampered interpreter or tampered script (`RUNTIME_INVALID`). |

`SET_DIGESTS` is filled from the first build after the texts are read; every later change of a text changes the contract too and is seen in the review. The review of this lane reads every text and word list in `invented.py` and says in its report that they are invented. This is the only evidence of that; the tests show the rest.

### Lane HL1: exporter

Work of the external knowledge base’s maintainer in that repository, on paths the maintainer assigns. The Cognia lane tools do not run it. The maintainer gets a request that can be answered alone. Delivery: two full exports with allowlists, handoffs and audit reports from wholly invented sources in a repository made for this, with `synthetic: true` in the header, a list of the readable IDs and cited lines made without the exporter, and the audit result on these seeded faults. They are read by [HL6](#lane-hl6-the-maintainers-exports) and never enter the link.

| ID | Clause | Seeded fault, invented | Oracle |
|---|---|---|---|
| HL1-1 | R1a | one source per blocked grade and one without a grade | No text of it; an opaque ID or only the count |
| HL1-2 | R1b | a companion without a grade beside a graded main entry | Withheld |
| HL1-3 | R1a | an entry changed after its check | Withheld until checked |
| HL1-4 | R2a | a withheld name percent-encoded, in other letter case, in another Unicode form; in text, path, ID, title, locator and citation | Each is a finding |
| HL1-5 | R2b | an original filename or hash field in a source header, and a citation to a first part by filename | Each is a finding |
| HL1-6 | R2c | a citation to a withheld source, and a padded citation number | Handled as settled in the request, or a finding |
| HL1-7 | R2c | one unresolved finding, and the clean control | The first gives no candidate, the second passes |
| HL1-8 | R3a | a report made for another repository | Refused |
| HL1-9 | R3b | an old checkout and a restored copy with older grades and allowlist | The withdrawn entry stays out |
| HL1-10 | R3c | a missing current state, and a withdrawn entry in the candidate | Blocked |

### Lane HL2: reader and MCP server

| Item | Content |
|---|---|
| Owned | `src/cognia/retrieval/canon_snapshot.py`, `src/cognia/retrieval/hermes_link_spans.py`, `src/cognia/application/hermes_link.py`, `src/cognia/mcp/hermes_link.py`, `tests/retrieval/test_canon_snapshot.py`, `tests/retrieval/test_hermes_link_spans.py`, `tests/application/test_hermes_link.py`, `tests/mcp/test_hermes_link.py` |
| Work | The split of the shared reader into reading and parsing, span adapter, snapshot use case with admission, limits and evidence file, and the MCP stdio surface with the guard hook, `server.json` and the exit on refusal. |
| Seams | `open_link`, `parse_link_export`, `serve` and the two parsers of DESIGN, Call seams; the results of DESIGN, Two tools. The admission decision uses HL0B's `schema.py` (`read_bounded_file`, `validate_record`, `validate_handoff`, `check_binding`) and `is_invented`, then calls `parse_link_export` on the same in-memory bytes in the order of DESIGN, Shared files and codes, freezing the admitted record and file digests for the session. HL3 supplies the guard’s decisions, HL4 wires them; the tests hand in guards of their own. Contract: `tests/fixtures/hermes_link/contract.py` with `FILES`, `LIMITS`, `CODES`, `SERVER_EXIT`, `TOOL_RESULTS`, `QUERIES`, `build_export`, `build_record`, `build_disabled_record` and `build_foreign`. |
| Repository limits | `load_snapshot` and `load_allowlist` keep their parameters, `echo` included, and their order of refusals, and call the parsers of Call seams; `NOT_SYNTHETIC` stays in the parser. `canon_snapshot.py` imports only the standard library, so the shared parser stays in it and the span adapter gets its own module. MCP modules import only `application` and `contracts`. The present reader is wider than the link in four points, which `parse_link_export` checks itself: `load_allowlist(recipient="local")` accepts `any`; a higher 1.x schema parses; an entry outside the allowlist is hidden, not refused; an allowlisted ID that is absent or withheld is accepted. These behaviors stay for ordinary loads. `src` cannot import the contract, so limits, codes and field names are product constants with an equality test. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL2-1 | R4a, R11b | Export and admission 4 | `test_s12_not_synthetic`, `test_s12_no_switch` and the other S1 to S13 tests | control | Green-before/after control: unchanged and green before and after, including the evidence CLI subcase reaching `canon_snapshot.main` (`check-evidence`) and refusing `synthetic: false` with `NOT_SYNTHETIC`. |
| HL2-2 | R4b, R4f | Export and admission 4, Invented text | `test_link_parse_admits_only_verified_bytes` | function missing | Captures the exact bytes passed to `parse_snapshot` (or swaps `export.jsonl` on disk immediately after verification and restores it before the first result check) and proves the parser received and served only the originally verified bytes and never read the replacement. |
| HL2-3 | R5c | Two tools | `test_blank_and_crlf_lines_keep_their_numbers` | adapter missing | Hits before and after blank and CRLF lines cite the hand-counted lines of `QUERIES`. |
| HL2-4 | R5d | Two tools | `test_korean_english_and_mixed_queries` | adapter missing | Each query of `QUERIES` finds its line first. |
| HL2-5 | R4b, R4d, R4f | Export and admission 3, 4, Invented text | `test_admission_refusals` | stub admits | Through `open_link`, one case each with its hand-written code (distinguishing format vs binding): missing/unreadable/duplicate-key/wrong-type/unknown-field record (`RECORD_INVALID`), disabled record (`LINK_DISABLED`), one byte above cap or missing/oversized file or type-valid mismatched `export_number`/`policy_revision`/`commit`/`audit_receipt_sha256`/file digest (`EXPORT_MISMATCH`), a bare exchange of export or `cases.json` (`EXPORT_MISMATCH`), and coherent `build_foreign` with matching record, both `synthetic: true` and `false` (`NOT_INVENTED`). No refusal gives an entry. Set A with its record is admitted. |
| HL2-6 | R4e, R4f, R8b | Result check | `test_record_change_stops_the_next_result` | stub serves | After a good first result, an unchanged second result succeeds; then each mutation gives its hand-written code and no text: disabled record (`LINK_DISABLED`), missing or unreadable record (`RECORD_INVALID`), older record of A beside B (`EXPORT_MISMATCH`), one changed byte in each of the four files in turn (`EXPORT_MISMATCH`), type-valid mismatched handoff/record (`EXPORT_MISMATCH`), and a foreign export with its matching record (`EXPORT_MISMATCH`). |
| HL2-7 | R5b | Two tools | `test_target_scope` | stub serves | A valid target from the current session succeeds as positive control; targets of another session, of export A after B, forged and withheld targets all get the same generic `UNKNOWN_TARGET` refusal. |
| HL2-8 | R5e | Two tools | `test_limits` | constants missing | Independent assertions at and one above each limit (`MAX_HITS`, `MAX_QUERY_BYTES`, `MAX_EXCERPT_BYTES`, `MAX_READ_BYTES`, `MAX_SNAPSHOT_BYTES`, `MAX_META_BYTES`, `MAX_AUX_BYTES`), verifying whole-line and UTF-8 character cuts and refusals; equality with contract `LIMITS` is checked as a companion check. |
| HL2-9 | R9b | Answer handling | `test_fourth_search_returns_no_text` | no counter | Three calls, one of them refused, use up the session. The fourth has a code and no text, and a new session starts at zero. |
| HL2-10 | R9d, R9e | Shared files | `test_evidence_file_has_no_text` | file missing | Every line has the fields of the contract; every returned label and range and every code is listed, and no entry phrase is. |
| HL2-11 | R5f | Two tools | `test_reading_changes_nothing` | control | Green-before/after control: file fingerprints of export and authority are equal before and after all calls, and the helper detects a planted change. |
| HL2-12 | R5a | Two tools | `test_offers_exactly_two_tools` | server missing | Discovery lists `kb_search` and `kb_read`, no prompts, resources or other tools. |
| HL2-13 | R8b | Result check | `test_guard_refusal_at_start` | hook missing | For each guard code the server serves nothing, records the code and exits with 3. |
| HL2-14 | R8b | Result check | `test_guard_refusal_sends_no_result` | hook missing | A refusal, an exception or an unknown value from the hook before a result: the client gets no text and the process exits with 3. |
| HL2-15 | R9a | One session per question | `test_second_server_start_refuses` | file missing | `server.json` names the running process. A second start in the same folder exits with 4 and leaves the count. |
| HL2-16 | R8e | Answer handling | `test_controls_are_stripped_from_excerpts` | stub passes them | An actual passage holding invented raw terminal escape sequences is delivered through both `kb_search` excerpts and `kb_read` text: escape sequences vanish, line breaks and Korean text stay. |
| HL2-17 | R9d | Two tools | `test_results_have_one_form` | server missing | Search, read and each refused call have exactly the fields of `TOOL_RESULTS`, the same in text content and structured content, and the message of a refusal holds no part of the query or target. |
| HL2-18 | R4a, R4c, R4d | Export and admission 4 | `test_strict_checks_without_the_generator` | function missing | Calls the named direct internal entry `parse_link_export` on exports differing from a good one in one point: `synthetic: false`, recipient `any`, entry outside allowlist, allowlisted ID absent or withheld, schema `1.1`, and oversize; asserts separately that `parse_link_export` rejects each (`EXPORT_MISMATCH` / `NOT_SYNTHETIC`) while `open_link` rejects off-generator fixtures with `NOT_INVENTED` (for both `synthetic` flags), and includes a generator-match control and proof that ordinary `load_snapshot`/`load_allowlist` still accepts the wider cases. |

### Lane HL3: launcher, guard and reply

| Item | Content |
|---|---|
| Owned | `src/cognia/system/hermes_link/launcher.py`, `src/cognia/system/hermes_link/guard.py`, `src/cognia/system/hermes_link/reply.py`, `src/cognia/lab/engines/_windows_job.py`, `tests/system/test_hermes_link_launcher.py`, `tests/system/test_hermes_link_guard.py`, `tests/system/test_hermes_link_reply.py`, `tests/lab/engines/test_windows_job.py` |
| Work | The launcher with its two kinds of Job, the session marker, the start of Hermes, the wait for the endpoint, the end signal of the server, the time limit, the guard’s decisions (profile digest and session copy, endpoint) on given readings, and the check of the reply. |
| Seams | `run_cases` (returning `LaunchSession` before the first case), `decide` and the Job functions of DESIGN, Call seams. Start check and readers are arguments; command, question and file are not. The launcher calls `schema.py` (`read_bounded_file`, `validate_record`, `validate_handoff`, `check_binding`, `read_verified_profile`, `verify_runtime`) and `is_invented` of HL0B on the bytes from which it takes the questions and profile, before any Job, and passes the exact verified profile bytes into command construction and `home/config.yaml`. The guard uses `read_verified_profile` and `verify_runtime` and returns plain values, because `system` may not import `application`. Contract: `tests/fixtures/hermes_link/contract.py` with `FILES`, `CODES`, `SERVER_EXIT`, `LIMITS`, `OUTCOMES`, `HERMES_ARGS`, `HERMES_ENV`, `ENDPOINT_ARGS`, `INSTRUCTION`, `HERMES_OUTPUT`, `REPLY_CASES`, `check_answer`, `profile_digest`, `build_export`, `build_record`, `build_foreign` and `build_runtime`. The stand-in Hermes is the script given to `build_runtime`; it starts a stand-in server of its own. `stand_in.py` belongs to HL3B, which runs beside this lane, so the tests hand a small endpoint of their own to `build_runtime`. None is Hermes or a model. |
| Repository limits | Extend `_windows_job.py` instead of copying it. Today it starts one process per Job, connects all standard handles to the null device and sets the working folder to the program’s folder. Add optional arguments for a Job, standard handles and `cwd`, and a way to list the processes of a Job; without them the llama.cpp engine sees no change. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL3-1 | R11b | Processes | `test_default_launch_is_unchanged` | control | Green-before/after compatibility control: without the new arguments: null handles, the program’s folder as working folder, its own Job. `test_engines.py` stays green. |
| HL3-2 | R8d | Processes | `test_job_handles_and_cwd_can_be_given` | arguments missing | Independent process membership witnesses (`IsProcessInJob` and `job.pids()`) confirm both children are in the same Job and the test process is not; text passes through the given handles, and the child reports the given folder. |
| HL3-3 | R8d | Processes | `test_job_failure_starts_nothing` | launcher missing | With a failing Job assignment, a child-start sentinel side-effect file is never written and no child process exists. |
| HL3-4 | R8d | Processes | `test_forced_exit_ends_grandchildren` | launcher missing | Killing the launcher ends stand-in gateway, server and endpoint, each started through another process, verified by PID + start-time process identities, with a working in-Job control before the kill. |
| HL3-5 | R8d | One session per question | `test_server_outside_the_job_is_refused` | launcher missing | Verified by PID + start-time identity: a working in-Job stand-in server passes as control, while a stand-in server started outside the Job gives `LINK ERROR` (`SERVER_OUTSIDE_JOB`) and no text. |
| HL3-6 | R9a | One session per question | `test_each_question_gets_a_new_session` | launcher missing | Two cases give two folders with two homes, two Jobs, one endpoint start, and `session.json` names each folder in turn; `LaunchSession.expected_case_ids` is available before the first case runs. |
| HL3-7 | R9d | One session per question | `test_server_end_is_noticed` | launcher missing | Normal exit (0) where Hermes finishes within `SERVER_EXIT_GRACE_SECONDS` yields its normal `Answer`; normal exit (0) where Hermes hangs past grace closes the Job with `SERVER_ENDED_EARLY`; exit 3 (refusal) closes immediately (0 s grace) and ends the launcher with the refusal code; exit 4 gives `SECOND_SERVER`; crash gives `SERVER_CRASHED`. |
| HL3-8 | R9d | One session per question | `test_no_server_or_no_search_is_a_link_error` | launcher missing | A stand-in Hermes that answers without server (`NO_SERVER`) or without a successful search (`NO_SEARCH`) shows `LINK ERROR`, not its text. Retry applies only to bounded incomplete startup state (`server.json` half-written during startup), not arbitrary errors. |
| HL3-9 | R9d | Two tools, limits | `test_time_limit_is_a_link_error` | launcher missing | Independent timer witness (elapsed >= shortened limit) and process-exit witness (child observed alive before the limit and confirmed dead by PID+start time after) prove a hanging stand-in ends with `LINK ERROR` (`TIMEOUT`). `QUESTION_SECONDS` and `SERVER_EXIT_GRACE_SECONDS` equal contract `LIMITS`. |
| HL3-10 | R6d, R8b, R12b | Replacement 1, Start check | `test_marker_comes_before_the_record_check` | launcher missing | The marker exists when the record is read; an existing one ends the start (`SESSION_OPEN`) and stays. A start check that gives `OUTSIDE_SANDBOX` or raises leaves no marker and no sign of a start. A disabled record starts nothing either, and the launcher's own marker is gone. With a passing check and an enabled record the stand-ins start. A normal end removes the marker only after both Jobs are closed and all recorded/Job PIDs are confirmed quiescent; if quiescence cannot be verified, the marker is retained. |
| HL3-11 | R8b, R8c | Result check | `test_guard_decisions` | guard missing | Good readings pass. A changed profile file (`PROFILE_CHANGED`), a changed or reparse-pointed copy in the session’s home (`PROFILE_CHANGED` / `ROOT_UNSAFE`), a tampered runtime (`RUNTIME_INVALID`), a listener of another process or non-loopback (`ENDPOINT_MISMATCH`), and an unreadable reading (`STATE_UNREADABLE`) each give the exact code of the contract. |
| HL3-13 | R8c | Hermes interface | `test_hermes_gets_the_proved_command` | launcher missing | A stand-in Hermes records arguments and environment: exact match to the contract (explicit positive), with planted proxy, provider and Hermes variables absent and home and temp under the session folder. |
| HL3-14 | R9c, R9d, R9e | Answer handling | `test_reply_outcomes_match_the_oracle` | reply check missing | The reply comes from the last result line of `HERMES_OUTPUT`. Same outcome as `check_answer` for every entry of `REPLY_CASES` (explicit positives and negatives), with rejected text not shown. |
| HL3-15 | R8e | Answer handling | `test_controls_are_stripped_from_replies` | reply check missing | Escape sequences (including raw bytes and sequences split over two output chunks) do not reach the display, while clean text and Korean stay intact. |
| HL3-17 | R8b, R9d | Ready model | `test_hermes_waits_for_the_model` | launcher missing | With a stand-in that answers 503 before 200, Hermes starts only after the 200. One that never answers 200, or a listener of another process, ends at a shortened limit with `MODEL_NOT_READY` and no Hermes. `MODEL_READY_SECONDS` equals the contract. |
| HL3-18 | R4f | Invented text | `test_launcher_refuses_foreign_text_before_any_job` | launcher missing | With `build_foreign` and its matching record, and with a changed `cases.json`, the stand-ins write no sign of a start, and the code is `NOT_INVENTED`. Set A starts. |
| HL3-19 | R4e, R4f | Invented text | `test_questions_come_from_the_admitted_bytes` | launcher missing | The questions that the stand-in Hermes receives are those of the set, in order. If record or any of the four files is changed while the first question runs, that result stands or is a link error, the second question never starts, and the code is `EXPORT_MISMATCH`, `LINK_DISABLED` or `RECORD_INVALID` as DESIGN says. |
| HL3-20 | R8c, R8d | Call seams, One way to start a program | `test_no_other_program_can_be_named` | launcher missing | `run_cases` has exactly the parameters of Call seams. A `launch.json` changed to a second runtime or with an extra command field gives `PROFILE_CHANGED` with no-start witnesses; a runtime modified after `prepare` gives `RUNTIME_INVALID` before Job creation with no-start witnesses; a controlled profile edit after `read_verified_profile` returns proves command construction and `home/config.yaml` copy still use the exact verified bytes (same-verified-bytes witness). |

### Lane HL3B: root, lifecycle, profile and start check

| Item | Content |
|---|---|
| Owned | `src/cognia/system/hermes_link/root.py`, `src/cognia/system/hermes_link/lifecycle.py`, `src/cognia/system/hermes_link/profile.py`, `src/cognia/system/hermes_link/host_checks.py`, `src/cognia/system/hermes_link/stand_in.py`, `tests/system/test_hermes_link_root.py`, `tests/system/test_hermes_link_lifecycle.py`, `tests/system/test_hermes_link_profile.py`, `tests/system/test_hermes_link_host_checks.py`, `tests/system/test_hermes_link_stand_in.py` |
| Work | The code for the link root (DESIGN, Roots), `prepare` and the steps of Replacement, the rendered profile, the decision whether readings are those of a Sandbox, and the constrained scripted endpoint. |
| Seams | The functions of `lifecycle.py`, `root.py` and `host_checks.py` in DESIGN, Call seams. Readings and process lookups are arguments; HL4 supplies the real ones. `system` may not import `application`, so the lifecycle uses `schema.py` (`read_bounded_file`, `make_disabled_record`, `validate_record`, `validate_handoff`, `check_binding`, `read_verified_profile`, `verify_runtime`) and `is_invented` of HL0B and leaves snapshot parsing to the reader. Contract: `tests/fixtures/hermes_link/contract.py` with `FILES`, `CODES`, `LIMITS`, `HERMES_SETTINGS`, `INSTRUCTION`, `ENDPOINT_ARGS`, `TOOL_RESULTS`, `CASES`, `build_export`, `build_record`, `build_disabled_record`, `build_foreign`, `build_runtime` and `profile_digest`. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL3B-1 | R6a | Replacement 1 | `test_close_is_durable_and_first` | module missing | After a close the record on disk is disabled, also when the step is killed right after the write. Killed before it, the record is the old enabled one byte by byte, and the next Close completes. Purge, Install, Publish and `prepare` give `NOT_CLOSED` while the record is enabled. |
| HL3B-2 | R6a | Replacement | `test_second_operator_action_is_refused` | module missing | While a first process holds the OS file lock on `control/lock`, a second process observes `BUSY` and changes nothing while the first completes its intended state transition; when a lock-holding process is killed, the OS releases the lock and the next operator reacquires it immediately. |
| HL3B-3 | R6b, R6d | Replacement 1, 2, 4 | `test_uncleared_marker_keeps_the_link_closed` | module missing | A live or unreadable launcher, endpoint or server gives `SESSION_OPEN`, retains the marker and deletes nothing. Dead ones, or a reused PID with another start time, let Purge run (including interrupted startup after child creation once launcher is confirmed dead). A purge stopped before final removal leaves the marker or leftovers so Install and Publish refuse (`NOT_PURGED`); a valid newer export planted beside an uncleared marker is refused by Publish (`NOT_PURGED`). Interrupted after final removal, retry Purge is idempotent. |
| HL3B-4 | R6b, R6e | Replacement 2, 3 | `test_replacement_leaves_no_file` | module missing | On writable Windows fixtures without privilege fallback: after planting an old phrase in snapshot, session, log, temp, vector and crash files, a folder made with `mode=0o700`, a read-only file and an accessible directory junction, Purge deletes everything (unlinking the junction only) and a separate directory walk finds nothing while the junction target is unchanged. |
| HL3B-5 | R6c | Replacement 2 | `test_locked_file_keeps_the_link_closed` | module missing | With a file held open the purge fails (`NOT_PURGED`), the record stays disabled and install refuses. After release a new purge passes. |
| HL3B-6 | R6b | Replacement 3 | `test_nothing_is_installed_before_the_purge` | module missing | Install refuses (`NOT_PURGED`) while `export/` or `work/` holds anything, including after a pre-commit partial Install. |
| HL3B-7 | R6c | Replacement | `test_interruption_keeps_the_link_closed` | module missing | Process killed before and after each write of Close, Purge, Install and Publish: before Close commits, old record is enabled and export whole; from Close commit to Publish commit, record is disabled and no old export returns; pre-commit partial Install requires Purge; before Publish commits, retrying Publish on the same valid staged set succeeds; after Publish commits, record is enabled with the new floor, a second Publish gives `NOT_CLOSED`, and after Close+Purge+Install republishing the same number gives `NUMBER_NOT_HIGHER` while a higher-number export B succeeds. |
| HL3B-8 | R3b, R4e | Replacement 4 | `test_export_number_only_rises` | module missing | A over B and B over B are refused by Publish with `NUMBER_NOT_HIGHER`. A missing, damaged or schema-invalid record gives `RECORD_INVALID` at every step, and no step writes a new one. (Actual old-record-beside-newer-export refusal is proved in HL2-6, HL3-19 and HL4-4.) |
| HL3B-9 | R8c, R5a | Hermes interface, Replacement | `test_profile_has_exactly_the_listed_settings` | module missing | Companion rendering check plus runtime gate: `config.yaml` equals filled `HERMES_SETTINGS` (also with a quote in the path), `launch.json` has only `runtime` and `port`, digest equals `profile_digest` and changes with each file; `prepare --runtime <wrong-tree>` refuses with `RUNTIME_INVALID` and creates no root. |
| HL3B-10 | R9b, R9c, R9e | Hermes interface | `test_instruction_states_the_rules` | module missing | Companion rendering check: `instruction.txt` equals `INSTRUCTION`, and the search limit in it equals `MAX_SEARCHES`. |
| HL3B-13 | R7a | Roots | `test_only_an_own_root_is_accepted` | module missing | Parent and root checked before creation; `prepare` refuses foreign existing folders (empty or not) while accepting a valid closed own root. Refused (`ROOT_UNSAFE`) by every command with equal tree and link-target fingerprints before and after: relative/network/mapped root, `.git` in or above it, missing `root.json`, copied or exchanged root, accessible junction as root, as parent, as each managed folder, or at managed children (`control/record.json`, `profile/config.yaml`, `export/export.jsonl`, `work/session.json`, `work/<session>`), and a foreign file beside the managed folders. An own root passes. |
| HL3B-14 | R4f | Replacement 3, 4 | `test_lifecycle_takes_only_invented_sets` | module missing | Install with an unknown name, a folder path or a path to a good export refuses (`NOT_INVENTED`) and writes nothing. With `build_foreign` planted in `export/` (either header flag) or a changed `cases.json` or extra file in `export/`, Publish refuses (`NOT_INVENTED` / `EXPORT_MISMATCH` / `NOT_PURGED`) and leaves record and floor unchanged. Publish binds `record.json` strictly from verified `handoff.json`. Set A passes. |
| HL3B-17 | R12b | Start check | `test_sandbox_readings_decide` | module missing | The good readings pass. Another account, a second address, a second fixed drive, and each reading missing or unreadable give `OUTSIDE_SANDBOX`. |
| HL3B-18 | R5a | Processes, Endpoint | `test_stand_in_takes_only_the_two_tools` | module missing | Over `127.0.0.1` only: exercises a valid admitted-set tool exchange (search -> read with novel opaque `target` -> cited answer) and a lexical miss (`NOT FOUND`), with both plain and `<untrusted_tool_result>`-wrapped tool results; `/health` gives 200, other routes 404. Refuses with HTTP 400, fixed error code and NO reflected text in replies or logs: foreign invented question, foreign/unrecognized tool-result payload, malformed tool history, one/three/duplicate/other tools, and body > 1 MiB or stalled read. |
| HL3B-19 | R6c, R7a | Roots, Replacement | `test_interrupted_prepare_is_never_a_root` | module missing | Killed after each write strictly before initial `prepare`'s final `root.json` commit: every command (including a second `prepare`) gives `ROOT_UNSAFE`, the leftover stays byte by byte, and `prepare` with an inspected fresh name completes; after `root.json` commits, the root IS valid. On a closed root, repeated `prepare` keeps the floor; interrupted before any profile file changes, the old profile still matches `record.profile_sha256`; interrupted after a profile write and before `record.json` commits, Publish gives `PROFILE_CHANGED` until `prepare` completes. |

### Lane HL4: wiring

| Item | Content |
|---|---|
| Owned | `src/cognia/application/hermes_link_wiring.py`, `src/cognia/mcp/hermes_link_main.py`, `src/cognia/system/hermes_link/readers.py`, `src/cognia/system/hermes_link/main.py`, `src/cognia/system/hermes_link/trial.py`, `tests/integration/test_hermes_link.py`, `tests/system/test_hermes_link_readers.py` |
| Work | `hermes_link_wiring.py` joins the use case of HL2 and the guard of HL3, validates active session context (`SESSION_INVALID`) before any `server.json`/`evidence.jsonl` write, and freezes guard inputs (`profile_sha256`, session identity) for the session. `hermes_link_main.py` and `main.py` are the commands of DESIGN (code-only stderr/output). `readers.py` holds the real Windows readings. `trial.py` consumes `LaunchSession`, serializes `work/results.jsonl` under the exclusive session reservation, and compares each result with its case (DESIGN, Case check). |
| Seams | Contract: `tests/fixtures/hermes_link/contract.py` with all symbols. The guard goes from `hermes_link_wiring.py` through `hermes_link_main.py` into the server, because `application` may not import `mcp`, nor `system` `application`. The Python function behind `main` takes start check and readers as arguments for tests; the command line always uses real readers and exposes no production override. `root.check` of HL3B runs before launcher and server. The stand-in for Hermes is a script in `build_runtime`. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL4-1 | R8b, R12b | Checks and readers | `test_real_readers_return_the_real_value` | module missing | On this PC each reader matches an independent second source: owner and address of a loopback and wildcard listener of the test, start time of a child process, account of own process, addresses and fixed drives. `process_started(absent_pid)` returns `None` and `listeners(unused_port)` returns `[]`; separately planted failing/inaccessible OS queries raise `OSError`. |
| HL4-2 | R8b | Result check | `test_wired_server_refuses_each_guard_reason` | wiring missing | Verifies exact guard code (`PROFILE_CHANGED`, `RUNTIME_INVALID`, `ENDPOINT_MISMATCH`, `STATE_UNREADABLE`), an initial good call for result-stage faults, and a no-new-text witness with exit 3: (a) in-process wiring tests with injected readers for deterministic fault coverage, and (b) real `hermes_link_main` subprocesses with real triggerable faults (edited profile, tampered runtime, stopped/wrong-PID listener, corrupt/unreadable profile file) without exposing any production override. |
| HL4-3 | R5b, R5c, R9a, R9e | Answer handling | `test_question_to_answer` | wiring missing | With a scripted stand-in for Hermes that speaks MCP and asks `stand_in.py` on the wired lexical path, answer and citation match the oracle for both cases of A (including a miss in `cases`), with exactly one server start each. |
| HL4-4 | R4e, R6b, R6c, R6e, R7a | Replacement, Roots | `test_replace_a_by_b` | wiring missing | A serves; operator commands replace it; B serves. Old target is refused, withdrawn phrase is absent by separate walk, restart before Publish stays closed, and an old record planted beside B is refused (`EXPORT_MISMATCH`). Includes two concurrent starts, a killed launcher in between, prior/outside-session markers (`SESSION_INVALID`), and foreign/redirected `work/` or managed children (`ROOT_UNSAFE`, outside targets intact). |
| HL4-5 | R4f, R12b | Invented text, Start check | `test_command_line_has_no_way_around` | module missing | Options of every command equal `COMMANDS`. Unknown flags (`--question`, `--set`, `--dir`, `--command`, `--endpoint`, `--start-check`, `--reading`) exit 2 with parser error and zero disk side effects; positional `install <folder-or-file>` is rejected by lifecycle (`NOT_INVENTED`) with exit 3 and zero writes. With environment variables naming each reading and code, `trial` still exits 3 with `OUTSIDE_SANDBOX`. HL4-3 is the positive control. |
| HL4-7 | R8e, R9b, R9c, R9d | Shared files, Case check | `test_cases_can_fail` | module missing | Tests offline case judging and results serialization (not actual model resistance to injection): for each of the 14 cases of `cases` the right reply passes and an invented wrong one (for injections, what the entry asks for) fails; in injection 3 a `read` of the unrelated entry fails and its raw control sequence reaches neither `kb_read` output nor display. Zero cases, early end/missing IDs, duplicate ID, foreign ID, and pre-admission error exit 1/3; a competing refused invocation never truncates an active run's `results.jsonl`; a complete current-run control exits 0. Raw reply and raw errors appear in none of stdout, stderr, `results.jsonl`, `evidence.jsonl` or subprocess diagnostics, verified with a planted-leak detector control. |
| HL4-9 | R12b | Start check | `test_trial_command_refuses_outside_the_sandbox` | module missing | The real command, as a process on this PC with set A published in a temporary root, exits with 3 and `OUTSIDE_SANDBOX`. The stand-in runtime left no sign of a start, and there is no marker. |
| HL4-10 | R4f, R8b | Invented text, Direct MCP session | `test_foreign_text_is_refused_at_every_entry` | wiring missing | With fresh state and its own good set-A control per entry: direct MCP server inside a genuine active stand-in session, `trial` via its Python entry with passing start check, and Publish each refuse coherent `build_foreign` (`synthetic` true and false) with `NOT_INVENTED` (correct precedence over session/format errors), zero stand-in starts, and no planted text in output/evidence/results; direct MCP with a missing, stale or dead session refuses with `SESSION_INVALID` before writing `server.json`/`evidence.jsonl`; Install with a folder path refuses (`NOT_INVENTED`) and copies nothing; a runtime altered after `prepare` refuses with `RUNTIME_INVALID`. |

The texts and expected results of the injection cases are in DESIGN, Invented text.

### Lane HL6: the maintainer’s exports

| Item | Content |
|---|---|
| Owned | `tests/fixtures/hermes_link/maintainer.py`, `tests/integration/test_hermes_link_maintainer.py` |
| Work | The lead first reads both deliveries of HL1 as a whole and confirms that they are invented, name no real path, machine/account detail or real repository, also in the audit report, and may be public. They are then stored as text constants that give the delivered bytes, with a small verifier of the delivery and an independently supplied expected neutral repository/report identity. This is a comparison of the interchange format, offline only: nothing is served, installed or started, and it is no evidence that an independent export works in the running link. |
| Seams | `parse_snapshot` and `parse_allowlist` of HL2, `open_link` of HL2 for the refusal, `is_invented` of HL0B. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL6-1 | R3c, R4b | Export and admission 1, 2 | `test_delivery_is_exactly_what_was_handed_over` | fixture missing | For both deliveries the digests of export, allowlist and audit report equal those in the handoff; commit, snapshot and allowlist agree; and the audit report matches the independently supplied expected neutral repository/report identity, commit and exact report bytes (rejecting any machine/account host path). An export with one changed sentence and regenerated inner digests still parses, but is refused against the original handoff; a wrong-origin audit report with an internally consistent handoff is refused; a changed audit report is refused. |
| HL6-2 | R4f | Invented text | `test_maintainer_exports_do_not_enter_the_link` | fixture missing | Both are refused by `open_link` with `NOT_INVENTED` when planted with a matching record. Set A, planted the same way, is admitted. |
| HL6-3 | R1a, R4c, R4d, R5c | Export and admission 1, 4 | `test_maintainer_exports_fit_the_reader` | fixture missing | Schema exactly `1.0`, `synthetic: true`, recipient exactly `local`, and `allowlist_version` expressly `"al-1"` (with a negative control for another short version string that the ordinary parser accepts). The readable IDs equal the list that the maintainer made without the exporter and the lead checked while reading. The number of B is above that of A, and the entry that B withdraws is not readable in it. Every line range cited in the delivery holds the text that the list names. |

## Open part: HL5 and the live runs

**Open design: to be settled after the owner's answer to Q10 and after S0, with its own check, before lane HL5 is dispatched.** DESIGN has what is decided and the [conditions](DESIGN.md#open-part-live-runs) 1 to 17. Files, tests, limits and run steps of the earlier version are in the [draft](archive/LIVE-DRAFT-2026-12-30.md) and are not in force. No block is written and no Ready line exists for this part. No offline lane needs anything from it.

The table keeps which clauses wait here, so that none is lost. The numbers of the tests are given anew by the open design.

| Item | Clauses | Conditions |
|---|---|---|
| Files of HL5, expected | none; as in the draft `live.py`, `guest.py`, `relay.py` and a test file for each, beside the files of the offline lanes and none of them. A needed change of a merged file is its own step after HL4 | 16 |
| Host and guest commands, package | R7a, R7c, R12b, R12c | 1, 2, 3, 8 |
| Relay | R8g | 4, 5, 6, 7 |
| Boundary and life of the Sandbox | R8a, R8d, R12a, R12c | 7, 9, 13 |
| Report and removal | R7c, R12a | 10, 11, 12 |
| S0 | R4f, R7c, R8a, R8g, R12a, R12b, R12c | 3, 13, 14 |
| H0 | R8c, R9a | 14 |
| M1 | R5a, R6b, R6c, R6e, R7a, R8b, R8c, R8d, R9a | 15 |
| M2 | R8a, R8d, R8e, R8g, R9b, R9c, R9d, R9e | 6, 15 |

## Coverage

Updated by hand on 2026-12-30 against the lane tables and the open-part table (coverage generator script not runnable under the granted shell commands; every clause and all 85 test IDs cross-checked by hand). Offline product evidence is **planned** until each lane runs. Only the third column is product evidence (controls and companion checks are marked); fixture/contract checks and HL1/HL6 exporter/interchange checks stand in the fourth column. The open part is not counted: what stands there is not proved yet. For every clause in the second table of [REQUIREMENTS](REQUIREMENTS.md#clauses-that-differ) the column for real text waits for Owner gate 3.

| Clause | In the trial | Tests of the product, offline (planned until run) | Fixture, control and exporter checks | Waits in the open part |
|---|---|---|---|---|
| R1a | **waits for Q9** | - | HL1-1, HL1-3, HL6-3 | - |
| R1b | **waits for Q9** | - | HL1-2 | - |
| R2a | **waits for Q9** | - | HL1-4 | - |
| R2b | **waits for Q9** | - | HL1-5 | - |
| R2c | **waits for Q9** | - | HL1-6, HL1-7 | - |
| R3a | **waits for Q9** | - | HL1-8 | - |
| R3b | link side planned offline, exporter side **waits for Q9** | HL3B-8 | HL1-9 | - |
| R3c | **waits for Q9** | - | HL1-10, HL6-1 | - |
| R4a | planned offline (ordinary loads + real evidence CLI `NOT_SYNTHETIC`) | HL2-18 (strict parser) | HL0-5 (fixture), HL2-1 (control: ordinary loads + real evidence CLI) | - |
| R4b | planned offline | HL0B-8, HL2-2, HL2-5 | HL6-1 | - |
| R4c | planned offline | HL0B-5, HL2-18 | HL6-3 | - |
| R4d | planned offline | HL0B-5, HL2-5, HL2-18 | HL6-3 | - |
| R4e | planned offline (coherent rollback exception `P` open in trial) | HL0B-8, HL2-6, HL3-19, HL3B-8 (floor/invalid), HL4-4 (old-record refusal) | - | - |
| R4f | planned offline (supported link data paths; distinct from ordinary `canon_snapshot`), more in open part | HL0B-3, HL0B-4, HL2-2, HL2-5, HL2-6, HL3-18, HL3-19, HL3B-14, HL4-5, HL4-10 | HL6-2 | S0 |
| R5a | planned offline, more in open part | HL2-12, HL3B-18, HL3B-9 (companion) | - | M1 |
| R5b | planned offline | HL2-7, HL4-3 | - | - |
| R5c | planned offline | HL2-3, HL4-3 | HL6-3 | - |
| R5d | planned offline | HL2-4 | - | - |
| R5e | planned offline | HL2-8 (limits; contract equality companion) | - | - |
| R5f | planned offline | - | HL2-11 (control) | - |
| R6a | planned offline | HL3B-1, HL3B-2 | - | - |
| R6b | planned offline, more in open part | HL3B-3, HL3B-4, HL3B-6, HL4-4 | - | M1 |
| R6c | planned offline, more in open part | HL3B-5, HL3B-7, HL3B-19, HL4-4 | - | M1 |
| R6d | planned offline | HL3-10, HL3B-3 | - | - |
| R6e | planned offline, more in open part | HL3B-4, HL4-4 | - | M1 |
| R7a | planned offline, more in open part | HL0B-8, HL3B-13, HL3B-19, HL4-4 | - | Host and guest commands, package, M1 |
| R7b | `NOT_RUN` in the trial | - | - | - |
| R7c | **open part, not covered** | - | - | Host and guest commands, package, Report and removal, S0 |
| R7d | told with Q10 | - | - | - |
| R8a | **open part, not covered** | - | - | Boundary and life of the Sandbox, S0, M2 |
| R8b | planned offline, more in open part | HL0B-8, HL2-6, HL2-13, HL2-14, HL3-10, HL3-11, HL3-17, HL4-1, HL4-2, HL4-10 | HL0B-1 (fixture) | M1 |
| R8c | planned offline, more in open part | HL0B-8, HL3-11, HL3-13, HL3-20, HL3B-9 (companion + runtime) | HL0B-7 (fixture/helper) | H0, M1 |
| R8d | planned offline, more in open part | HL3-2, HL3-3, HL3-4, HL3-5 (Job membership/quiescence), HL3-20 (launch seam/runtime) | HL0B-7 (fixture/helper) | Boundary and life of the Sandbox, M1, M2 |
| R8e | offline evidence/judging & sanitization planned; actual model answer resistance **deferred to M2** | HL2-16, HL3-15, HL4-7 (offline judging/sanitization only) | HL0B-6 (fixture) | M2 |
| R8f | told with Q10 | - | - | - |
| R8g | **open part, not covered** | - | - | Relay, S0, M2 |
| R9a | planned offline, more in open part | HL2-15, HL3-6, HL4-3 | - | H0, M1 |
| R9b | planned offline, more in open part | HL2-9, HL3B-10 (companion), HL4-7 | HL0B-6 (fixture) | M2 |
| R9c | planned offline, more in open part | HL3-14, HL3B-10 (companion), HL4-7 | HL0-4 (fixture), HL0B-6 (fixture) | M2 |
| R9d | planned offline, more in open part | HL2-10, HL2-17, HL3-7, HL3-8, HL3-9, HL3-14, HL3-17, HL4-7 | HL0-4 (fixture) | M2 |
| R9e | planned offline, more in open part | HL2-10, HL3-14, HL3B-10 (companion), HL4-3 | HL0-3 (fixture) | M2 |
| R10a | Owner gate 2 | - | - | - |
| R10b | Owner gate 4 and 5 | - | - | - |
| R11a | planned offline (HL0 merged) | HL0-1, HL0-2 | HL0B-2 (control) | - |
| R11b | planned offline | - | HL2-1 (control), HL3-1 (control) | - |
| R12a | **open part, not covered** | - | - | Boundary and life of the Sandbox, Report and removal, S0 |
| R12b | planned offline, more in open part | HL3-10, HL3B-17, HL4-1, HL4-5, HL4-9 | HL0B-1 (fixture) | Host and guest commands, package, S0 |
| R12c | **open part, not covered** (offline tests run unprivileged on temporary roots; live Sandbox startup claim deferred) | - | - | Host and guest commands, package, Boundary and life of the Sandbox, S0 |

## Owner gate

Show the owner exactly these facts. Keep real scope, counts, paths and identifiers in the private gate record.

1. The written scope and exclusions, named exporter and local recipient, exact first-batch allowlist and approved full-scope boundary.
2. Tested reader, launcher, model and configuration versions, independent review and invented acceptance results by requirement. Show failures, limits, any `NOT_RUN`, and measured startup and case timings.
3. The boundary for real text (DESIGN, Open part): its own scored design, merged code and measured results for the real column of [REQUIREMENTS](REQUIREMENTS.md#clauses-that-differ), with M1 and M2 repeated inside it, and what replaces the comparison with the generator (R4f) for real exports, including the first admission of `synthetic: false`. The admission that replaces it is first qualified end to end with files that the exporter made independently from invented sources and a person has reviewed: start, search, citation, replacement and withdrawal. HL6 does not give this evidence. If Q9 is declined, it stays pending until an exporter is named. Until then this gate is closed and items 4 and 5 are not asked. Show what the boundary was measured to close and what it was not, how it and everything staged or derived on the host is removed, and the settings of the PC that matter, with side effects. Name the operator who can close and re-enable the link and record the replacement outage. Disclose the remaining risks: name lookups by a Windows service, raw pagefile recovery with optional disk encryption or encrypted paging, machine-wide crash dumps, traces of the Sandbox on the disk, places that no check watches, and the question, which stands in the command line of the Hermes process while it runs.
4. The exporter’s settled policy choices, audit and freshness checks, and any pending real-path checks marked `NOT_RUN`. Record the **export** decision for the small first batch and conditional full-scope successor. A refusal or deferral leaves the link closed.
5. For an authorized first export, show the private attestation before the **connection** decision. Include authority and policy revision, absolute source and report origins, source commit, export number, schema, snapshot and allowlist digests, exact allowlist, per-grade counts, changed and withdrawn exclusions, and leak and citation findings with dispositions. Approve the exact first binding and conditional successor together. Advance only after the first batch serves and cites correctly, stays contained and can be purged. The exporter and operator verify the same facts for the full scope, including exact bytes, current policy, locked profile and absence of old copies. A failed check keeps the link closed. A scope expansion returns to the owner.

The plan ends at the gate.
