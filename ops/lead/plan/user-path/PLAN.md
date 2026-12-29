# Plan: one complete run of the user's path

State 2026-12-24. Round 3 scored 77/100. The lead ran the probe on `4bf7472`.
The runner changes were checked by replaying saved replies and with `python -m py_compile`.

## Purpose

Show by one real run on merged `dev` (`4bf7472`) whether a person with only `README.md` and the `kb` help texts
gets from an empty folder to a restored backup, and how long each step takes. No product code is added.
Only invented text, only `127.0.0.1`, no model, no GPU. The result covers the **installed product; install not shown**.

## How to run and repeat

Windows only, standard library only. The whole run has a 600 s deadline.

    {{REPOSITORY:backslash}}\.venv\Scripts\python.exe -B {{PACKAGE:backslash}}\plan\user-path\user_path.py [--work DIR]

- Work folder: `--work DIR`, default `%USERPROFILE%\cognia-user-path-<time>`. It must not exist. Before anything is
  created, its existing parents are checked read-only with the product's `private_folders.problem`; a refusal stops
  the run. No permission is changed. The folder stays after the run; delete it by hand when the findings are sorted.
  It lies outside `_pkg/tmp` because the product refuses data folders there (lead decision; replaces the brief).
- Records go in a new `_pkg/tmp/user-path/<time>/` folder. `results.jsonl` starts with P00 even if the location
  check refuses the work folder. Step rows include expected and observed values, timing and links to raw records.
  Launch records include argv, selector, duration and PID or error. Completion records include exit and timeout.
- Exit 0: every required step passed. 1: a step failed, a process survived or cleanup raised. 2: incomplete (a
  required step is `not_run`, `blocked`, `over_time` or `runner_error`, or the run stopped early). 3: not started:
  the work folder exists, or the parent check did not answer a clean `None` (summary and raw line are written).
- The 600 s clock starts before the parent check, which took 0.80 s in the probe against a 60 s limit. The default
  command limit is 120 s. The slowest recorded command was mixed ingest at 2.81 s. The runner reserves 40 s for
  cleanup. The probe ended with no survivors or cleanup errors and has no separate cleanup duration. Every
  process, including git, runs in its own Job Object with kill-on-close.
- Repeat: run the same command again. Never reuse or edit a result folder.
- A failed step does not stop later ones. A step whose prerequisite did not hold is `not_run` and names it.
  If P01-P03 do not all pass, no product step runs.

## Steps and oracles

The runner's `STEPS` and `REFUSALS` tables hold each exact oracle, fixed before the run. "Refused" means exit 1,
status FAILED, that code and message, a complete next command for the case, and the listed files unchanged.
"Hits" means an OK reply with complete coverage and the full fixed list of origins and fixture lines. Each hit has
one anchor with the fixed byte range and quote digest, and one span ref derived from the source ref and anchor.
"None" requires a literal empty hits list.

| Step | What | Passes only if | Source |
|---|---|---|---|
| P01 | checkout | HEAD is the full `4bf7472...`; `src` and `README.md` clean | task |
| P02 | isolation | home, registry, config inside the work folder; launcher imports this checkout; folder private | task |
| P03 | README lines | code blocks hold exactly the steps' lines, in order; help line present; MCP JSON equals the expected entry | README |
| A01-A03 | search, ingest, backup before setup | refused UNAVAILABLE "not set up"; names `kb setup "%USERPROFILE%\CogniaKB"`; config, backup folder unchanged | task 5 |
| L01 | setup below `_pkg/tmp` | refused INVALID_REQUEST "not verifiably private", names the profile command; config and folders unchanged | decision 1 |
| B00 | venv, install, activate | `not_run`, optional | decision 2 |
| B01-B03 | setup, `set`, sample note | fixed folders; `COGNIA_HOME` is this service; note bytes exact | README setup, quickstart |
| B04-B06 | first ingest, search, help | `added` 1; only `notes.txt`, fixed line; help lists `setup` | README expectations |
| B07 | setup's `next` `set` line | is a cmd `set` naming this service (read as data, never run) | setup output |
| B08 | setup's `next` commands | exactly the two allowed commands; both exit 0 | setup output |
| B09 | second setup | OK, `config_written` false, same two next commands; config, bindings, knowledge base unchanged | task 5 |
| B10 | setup on a non-empty folder | refused "Choose a new folder."; names `kb setup` with another folder; nothing changed | task 5 |
| B11 | new window without `set` | refused UNAVAILABLE "not set up"; names `set COGNIA_HOME=...` or `--data-root`; config unchanged | README |
| C01-C03 | Korean/English files, spaces, CRLF, CP949, UTF-16, empty, too large, PDF, DOCX, hidden | fixed rows: 7 added, 1 unchanged, 7 skipped, each with its reason | README own files |
| Q01 | searches in both languages | hits for each query; none for unread files | fixtures |
| C04-C06 | open source, context | exact read ref, anchor and line bytes; OK trace with full ref and fixed origin; context groups match verified hits for the same query | task 3, help |
| C07-C08 | single file (backslash), job | job id; SUCCEEDED | README manual, job status |
| C09 | single CP949 file | accepted with `LINES_NOT_SEARCHABLE`, the exact R5 warning, and no search hits | `cognia/ops/lead/plan/wave-1237/REQUIREMENTS.md:21` |
| C10-C12 | missing path, full path, wrong root | fixed error and complete whole-folder retry or valid `notes.txt` add with a fresh key. Config, bindings, service and documents unchanged | task 5 |
| C13-C16 | edit, rename, delete, ingest, remove | fixed rows and counts; both names; warning tied to the deleted hit; then gone | README own files, rename |
| D01-D04 | help forms, doctor, capabilities, reindex | both usage choices and positional rows equal the public list; doctor reports `fts` and `sqlite_integrity` PASS; evidence_only; 0 failed | help |
| W00 | no real `nvidia-smi` before the stand-in | a copy of `where.exe` in the server folder takes its place | task: no GPU |
| W01-W03 | web start, search, passage, context | address printed; pages 200; hits; exact passage and context group | README web |
| W04 | second start, same data | exit 1 BUSY with close-and-retry advice or a different private selector with a valid port. Config, bindings and KB bytes unchanged | task 5 |
| W05 | port held by the runner, fresh data root | startup exit 3, bind failure on that address, and a command for a different valid port. Evidence state unchanged. Runs after W00 independently of ingest | README web, web server |
| W06 | stop web page | no process left, port closed (job terminated) | README web |
| M01-M03 | MCP: start, list, search, read, close | advertises exactly `2026-07-28`, then the five read tools; hits and exact text; exit 0, none left | README MCP |
| M04 | older `initialize` handshake | diagnostic, not required: answered with a protocol version | open question 4 |
| K01 | answers before backup | hits or none per query; removed source traces: OK, same span, `to-delete.txt` line 1 | fixtures |
| F01 | backup | manifest format 1, root `documents`, exact bundle paths, sizes, digests and reported totals. User files match fixtures. Capture has Monday revision 1, Friday revision 2 and the removed walrus revision under the traced source | README backup, `test_backup.py` |
| F02-F03 | wrong backup path; restore onto live folder | refused "plain, separate folders" / "absent or empty"; complete `kb restore` command; nothing changed | task 5 |
| F04 | restore elsewhere | restored paths and fixture hashes. Every manifested file matches immediately after restore. The extra `service/kb-entry.json` equals the manifest entry | README restore, `test_backup.py` |
| F05-F08 | restore's `next`, `set`, rebind, search | cmd form; restored selector; rebound and configured; fixed hit | README restore |
| R01 | K01 again in the restored copy | same fixed values | task 4 |
| F09 | new file sent to the old copy | refused CONFLICT "not the current knowledge base"; names `kb rebind`; both copies unchanged | README CONFLICT note |
| F10-F11 | rename folder, `set` | only with no process alive; moved; selector is the new service | README move |
| F12-F13 | search, rebind without `--from` | refused UNAVAILABLE for the moved root with the complete rebind command for the old service path. Config, bindings, service and documents unchanged | task 5 |
| F14-F15 | rebind `--from`, search | rebound and configured; fixed hit | README move |
| V01 | K01 again in the moved copy | same fixed values | task 4 |
| G01-G02 | embed, meaning search | refused UNSUPPORTED_CAPABILITY on the moved selector, or a verified restored or original selector if needed | README meaning search |
| G03-G04 | pip upgrade, external drive | `not_run`, optional | README update, HANDOFF |
| H01-H07 | README manual example, second profile | each command as described; H07 removes, no hit, note bytes unchanged | README manual |
| H08 | H06's `kb trace` line again | the removed source's ref still traces | README line 139 |
| H09 | H03's line with key `second` | accepted with a job and source ref | README line 139 |
| H10 | H04's search line | same file and line found again | README line 139 |

Differences from a person's session: throwaway profile set by environment variables; the `set` value is carried by
the runner; venv `Scripts` on PATH instead of activation; `--no-browser --port`; UTF-8 pipes instead of a console.

## Probe

`probe.py` is archived (closed material, 2026-12-30) in `_pkg/archive/user-path-closed-20261230.zip`; restore it from there to run the command below.

    {{REPOSITORY:backslash}}\.venv\Scripts\python.exe -B {{PACKAGE:backslash}}\plan\user-path\probe.py --out DIR [--work DIR]

Use two new, separate paths. Work defaults to `%USERPROFILE%\cognia-user-path-probe-<time>` and uses the same
read-only parent check. The recorded run took 48 s of the 300 s budget, which reserves 15 s for cleanup.
`commands.jsonl` records requests, selectors,
exits and inventories, with byte-exact stdout and stderr in separate files. Inventories cover the knowledge-base
layout or bundle at each checkpoint. The shared-location setup attempt requires the parent check to confirm the
permission refusal first. The probe collects evidence about reply shape. The README, help, source and fixtures
continue to define the expected answers.

Recovery placeholders have fixed meanings. `<fresh-key>` means an unused single-file key for `notes.txt`.
`<backup-folder>` means an existing backup folder. `<new-folder>` means a new private sibling under the isolated profile, such as `CogniaOther`.
`<previous-service>` means the exact pre-move `CogniaRestored\service` path. The new command must stand on
its own. The fresh-port attempt uses a separate profile because web startup initializes lab files before binding.

## How findings become work

1. Read the step's raw record before counting a `fail`.
2. `fail` of kind `product` or `readme_gap` (README or printed guidance differs from the product): one tracker item
   each, with step id and raw file. For a gap, decide whether README or product changes.
3. `fail` of kind `runner`, any `runner_error`, or a wrong oracle: correct the runner, say why, repeat the whole run.
   Never patch a result or copy observed output into an oracle.
4. `blocked` and `over_time`: fix the condition or find the slow command, then repeat. `not_run`: follow its reason.
5. Record in `docs/MEASUREMENTS.md`: day, commit, host load, total and per-step seconds, verdict, decision.

## Expected findings

The brief's requirement 5 asks for the next command on refusal. Line numbers below refer to
[`commands.jsonl`](../user-path-probe-1/commands.jsonl). The checks for recovery and unchanged state still apply.

| Steps | Recorded evidence and applicable requirement |
|---|---|
| A01–A03 | Lines 4, 6, 8. UNAVAILABLE suggests editing `service.toml` or passing a bare option. The quickstart gives the complete `kb setup` command. `cli/evidence.py:178`, README:24. |
| B07, F05 | Lines 14, 78. Printed selectors are PowerShell assignments. The documented quickstart and restore steps use cmd. `application/kb_setup.py:260`, `application/kb_backup.py:543`, README:26,76. |
| B10 | Line 27. “Choose a new folder.” omits the setup command for that folder. `application/kb_setup.py:195`. |
| B11 | Line 29. UNAVAILABLE omits the complete cmd selector or search with `--data-root`. README:32 asks users to set the service folder in each new window. |
| C10–C12 | Lines 49, 51, 53. Missing file and full path prompts omit a retry command. Wrong root says “Not found.” `application/refusal.py:21,25`, `application/evidence.py:577`. |
| W05 | Line 69. Exit 3 and the Windows socket error identify the occupied loopback port in 1.44 s. No new `cognia serve --port …` command is printed. `web/server.py:48` delegates the bind to Uvicorn. |
| F02–F03 | Lines 74, 76. The messages ask for separate folders or an absent or empty destination. Both lack a complete restore command. `application/kb_backup.py:38,123`, README:75. |
| F12–F13 | Lines 88, 90. UNAVAILABLE directs the user to TOML setup. The move instructions require rebind with the old service path. `cli/evidence.py:178`, README:88. |

## Probe replay and runner corrections

| Steps | Observed and checked |
|---|---|
| D01 | Both help forms are identical CRLF output with a public `help` verb. Normalize line endings for parsing and include the advertised verb registered in `cli/evidence.py:99`. Both sections still require the full verb list. |
| W04 | BUSY and “Close it, then retry.” arrived on stderr in 0.83 s. Accept the CR before LF on that line. `application/wiring.py:607` gives the exact advice and `cli/main.py:286` prints it before the action line. |
| W05 | Fix the bind check to expect Uvicorn's startup-failure exit. The installed `uvicorn/server.py:193` exits with `STARTUP_FAILURE`, defined as 3 in `uvicorn/config.py:81`. The recovery check still fails on the recorded reply. |
| F01 | The probe's separate captured-source SQL failed to open the existing `documents/capture.sqlite` in 0.09 s. It omitted SQLite URI mode. The runner's history check now explicitly enables URI parsing, as in `storage/publish.py:568`, to open its qualified bundle database read-only. |
| P00, L01, B01–B04, B06, B08–B09 | Parent check replied `None`, shared setup gave the expected cmd advice, and setup paths, note hash, ingest row and help check matched. Both printed commands matched. Second setup reported `config_written: false`. The probe selected the service itself and did not execute the printed pair. |
| C01–C07, Q01 | The mixed ingest inventory and exact ordered rows matched. English and Korean searches each returned one hit with the expected enriched anchor. English read repeated the anchor and ref with CRLF text, trace returned the same origin and context returned a bare anchor with the same CRLF text. Single-file ingest with the backslash path returned a job ID. |
| C13, C16 | The changed ingest rows and counts matched, and each removal returned `removed: true`. |
| W00–W01, W06, M01–M03 | The probe reached web startup and recorded the printed URL. The web process lifetime was 2.66 s. MCP discovery took 1.81 s against the 30 s request limit, and list and read each took 0.11 s. The five tools and read ref, enriched anchor and CRLF text matched. MCP lifetime was 2.25 s, with exit 0 and no survivors at probe end. |
| F01, F04, F07, F09–F11, F14, G01–G02 | Backup took 1.61 s and restore 1.08 s. The existing managed-path filter correctly handled the two root databases, lexical catalogue and the three published files under 64-digit generation directories. The inventories matched all 82 payload files by size and digest after removing the bundle prefix, with only `service/kb-entry.json` added on restore. Rebind paths, the old-copy conflict and its command, the move and both unsupported-capability replies matched. |

The records support only the recorded parts of compound steps. For example, the probe did not save manifest or
sidecar contents, captured revisions, paired snapshots for refusal state, post-rebind config contents, or a port
closure check. It recorded the English read and trace and one MCP read. The full search lists, Korean read and
trace, MCP search, web HTTP checks, job status, and the older handshake still need a full run.

The corrected checks were also replayed with a missing public help row, a BUSY reply missing the retry sentence,
a bind reply naming the wrong port, and a capture missing the original Monday revision, respectively.

## Open questions

1. Must the README MCP entry work for clients that use the older handshake (M04)?

## What this run cannot show

- Install, activation, upgrade; another PC, Windows account or real profile; an external drive or other file system.
- The README's default web port; Ctrl+C; browser rendering; a real MCP client; the real GPU probe.
- Search by meaning with a model; large folders; real user files.
- Whether a person understands the text: a script follows lines it was given.
- A permission or path changed by someone else after the parent check; Cognia's own guard covers run time.

## The 10 round-3 deductions

| No. | What changed | Where |
|---|---|---|
| 1 (−1) | Independent fresh port check and verified earlier selector fallback with selector recorded | W05, G01–G02, `without_model`, `Run.launch` |
| 2 (−5) | Exact managed database and generation paths shared by backup and restore | `MANAGED`, `document_diff` |
| 3 (−2) | Qualified read-only version join, manifest format and roots, restored file digests and sidecar | F01, F04, K01/R01/V01, `captured` |
| 4 (−3) | Hash and ref validation, full passage and trace, context linked to an independently verified same-query search | `evidence`, `found`, `passage`, `traced`, `grouped`, C09 |
| 5 (−3) | Fixed refusal sentences, complete normalized remedies, relevant config, bindings and managed bytes compared | `REFUSALS`, `mistake`, `refused_serve`, `inventory` |
| 6 (−2) | Exact, unique and ordered ingest rows with counts. Both help forms parse against the public list | B04, C02, C13, D01 |
| 7 (−2) | Quoted profile expansion and validated job/source values passed as argv | H02, H05, H06, H08 |
| 8 (−2) | Both MCP lanes clean up on errors. Move closes empty jobs. Cleanup reports unresolved launches and survivors | `mcp_tools`, `mcp_stop`, `mcp_legacy`, `rename`, `cleanup` |
| 9 (−2) | One outer deadline, launch timing and PID, separate timeout and exit, location row on refusal | P00, `Run.launch`, `Run.execute`, `Tree.end` |
| 10 (−1) | Use parsed README MCP argv and each exact search row | P03, B05, F08, F15 |
