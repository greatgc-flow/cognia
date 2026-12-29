# Hermes link, slice B: the reader as a process

| Item | State (2026-12-30) |
|---|---|
| Scope | One lane, HR2, 9 pass clauses, 2 owned files. Needs no Hermes, model, Sandbox or owner's answer |
| Base | Cognia `dev` at `d234b61`, with the merged lanes HL0 (contract) and HR1 (reader) |
| Score | OPEN. Nothing is built; every test is `NOT_RUN` |

## Purpose

Start the two-tool server of slice A from an export folder as a program that speaks MCP over standard input and output.

**Proves:** on Windows, from this checkout, an SDK client starts the program on each invented export and lists and calls both tools. On A, a raw exchange also directly verifies natural server exit after stdin closes. The named rejection cases end with the specified diagnostic, a nonzero exit and empty stdout.

**Does not prove:** anything about Hermes, a model, answers or isolation. The process has the rights of its user; that it writes nothing is observed on the exercised paths, not enforced. That no other folder is served comes from the merged digest gate, of which the process tests are samples. Nor withdrawal: a session serves the bytes read at its start until it ends, and that B lacks an entry of A shows only what B contains. Nothing about other systems than Windows. Real text stays refused.

**The cut.** Admission, session, limits and tools are merged; missing is only what turns `serve` into a program. Withdrawal (backlog 103) stays its own slice. It needs a decision on what withdraws an export, a check before each result, and changes to merged behaviour: the closing sentence of both tool descriptions and the clauses HR1-4 and HR1-11 say today that a session keeps its export. The start needs none of that, so it comes first, and withdrawal can then be tested on a real process.

## Requirements

The numbers trace to the merged behaviour of HL0 and HR1, which HR2 exercises as a process. The draft they come from is not an authority here.

| Exercised in part | By |
|---|---|
| R4f (invented exports only, checked once at the start) | HR2-1, HR2-2 |
| R5a, R5c | HR2-1 |
| R5b, R5e, R9b | HR2-5 |
| R5f (exercised paths) | HR2-6 |
| R11a | HR2-9 |

HR2-3 guards the command's arguments, HR2-4 the wire and the end of input, HR2-7 the processes, HR2-8 the error of the process as a whole.

## Ordered lanes

Ready HR2: score 100, base d234b61, carried hermes-contract hermes-reader

Lead: `lane_ready.py` finds this line once `OPEN` is the reviewed number. Check the generated block for the two owned files. Give the lane line one quoted argument with these seven paths, the same as in the test command:

`"tests/mcp/test_hermes_link_process.py tests/mcp/test_hermes_link.py tests/application/test_hermes_link.py tests/integration/test_hermes_link_contract.py tests/storage/test_namespace.py tests/qualification/test_g1.py tests/kb_user/test_readme.py"`

### Lane HR2: start over standard input and output

| Item | Content |
|---|---|
| Owned | `src/cognia/mcp/hermes_link.py`, `tests/mcp/test_hermes_link_process.py` |
| State | The first file exists; the second is new, in an existing package |
| Work | Split `serve` in two, add `main` and the `__main__` block, correct the module docstring ("It has no entry point of its own"). No console script, subcommand, option, setting or dependency |
| Scope | A trusted caller names a disposable folder with an invented export. The merged digest gate serves only the two pinned pairs of bytes, after it has read the two named files as the file system resolves them |

#### Design

**Command.** From the checkout, with its `src` on `PYTHONPATH` and the absolute project interpreter: `<PY> -P -B -m cognia.mcp.hermes_link <folder>`. The module docstring says so. `-P` only stops Python from putting the working folder on the import path by itself; it does not clean import paths or startup hooks that the caller sets. `-B` stops bytecode caches. The merged rules leave no other place: the wheel excludes `hermes_link*`, and no shipped module may name a link module (HL0-2).

**Order.** The part of `serve` after admission moves unchanged, with its closing of the session, into a private coroutine that takes a snapshot and two streams. `serve(folder, read_stream, write_stream)` admits once and calls it. `main(argv=None) -> int` checks the number of arguments, calls `admit(Path(argument))` once, and then runs with `anyio.run` a wrapper that enters the SDK's `stdio_server()` and gives this very snapshot and the two streams to the same coroutine. The `__main__` block is `sys.exit(main())`. Both callers of the coroutine admit a folder first, so a start cannot serve another snapshot.

**Ends.** The table holds for `main` and the exchanges of the clauses.

| Case | Exit | Standard error | Standard output |
|---|---|---|---|
| Not exactly one argument; checked first | 2 | `error INVALID_REQUEST: Usage: python -m cognia.mcp.hermes_link FOLDER` | Empty |
| Admission raises `Refused` | 1 | `error EXPORT_MISMATCH: The folder does not hold an admitted invented export.` | Empty |
| Standard input closes after a valid exchange | 0 | Empty | Only the answers |
| Another `Exception` leaves admission or the session, once the transport has unwound | 1 | `error INTERNAL: Unexpected internal error.` | What was answered before |

Each line is the whole of standard error and repeats no argument, path or exception. The usage line is this program's own; there are no options, so `--help` is a folder that does not exist. **Unwinding can wait:** an escaping session error can wait for input closure if the SDK's input worker is blocked in a read. Errors of a request keep their merged MCP form and end nothing. Outside the table: a failing import before `main`, interrupts, and what the SDK prints about malformed traffic.

#### Clauses

New names are imported inside test bodies. Today the command imports the module, does nothing and ends with exit 0 and both outputs empty (observed at the base with a folder that does not exist).

| Red at the base | Clauses |
|---|---|
| Behaviour: exit 0 and no line where a refusal is due | HR2-2 (process), HR2-3 |
| Absence: after a successful start the output ends without a discovery result; the observer of HR2-6 still gives its record | HR2-1, HR2-4, HR2-5, HR2-6, HR2-7 |
| Absence: `main` cannot be imported | HR2-2 (in process), HR2-8 |
| None: controls, green before and after | HR2-9, the plants of HR2-6 and HR2-7 |

A broken pipe while sending counts as the stated red only with a clean exit 0 and no response. An expired limit, a failed start or a failed import of something else is a setup error.

Merged helpers, unchanged: `build_export` of `tests/fixtures/hermes_link/contract.py`; `entry`, `write_export` and `write_allowlist` of `tests/retrieval/canon_fixtures.py`; the constants and expected texts of `tests/mcp/test_hermes_link.py`. Successes and refusals are compared with the merged `_outcome` oracle of that file, which compares text and structured content; for answers received as JSON its input is the result parsed with the SDK's `CallToolResult`. `run_guarded` cannot serve here: it forbids process starts.

**One process helper** in the new file starts every child, synchronously and only on Windows; the process tests are skipped elsewhere.

- **Start.** `subprocess.Popen` with an argument list, byte pipes, `CREATE_NO_WINDOW` and `CREATE_SUSPENDED`. The helper owns a non-inherited, kill-on-close handle of a new Job Object (`win32job` of the installed pywin32) and disallows breakaway; the child is assigned to that job and only then resumed (`psutil.Process.resume`). So the whole tree is in the job from its first instruction, also the real interpreter that the environment's `python.exe` starts, and also the SDK's own nested job. On assignment failure the helper terminates the still-suspended direct child through its process handle, reaps it with a bounded wait and closes the handles; on resume failure it uses the cleanup of the assigned job (see "End"). Either failure fails the test.
- **Environment.** The SDK's `get_default_environment()`, `PYTHONPATH` = the checkout's `src`, `PYTHONIOENCODING=ascii`; the working folder is empty and inside `tmp_path`.
- **Wire.** Two threads read standard output and error at the same time, each up to 1 MiB, a cap enforced as fragments arrive; more fails the test. Output is cut at LF, a partial line is kept, and bytes after the last answer are kept through EOF. A request is a complete UTF-8 JSON-RPC 2.0 frame on one line, with a distinct ID and the merged tool-call metadata (the `_meta` of `_exchange`); discovery is `server/discover`. The response envelope, the matching ID and the expected result or error type are validated before the payload is compared.
- **End.** One limit, 60 s by default, covers every wait for a line or an exit and raises `TimeoutError`. On every way out, that limit or not, a `finally` block cleans up, independent of the exercise deadline and with limits of its own: it attempts `TerminateJobObject`, requires the job to count 0 active processes within 5 s, reaps the direct child within 5 s and shuts down the two reader threads within 5 s. It preserves the first cleanup error and closes pipes and handles, the job handle included, on every path, also when termination or the emptiness query fails. Any cleanup failure fails the test. Who ends the tree is therefore the job, not a list of process IDs; a process that the test did not start is never touched.
- **Natural end** means: the exit code came within the limit, and the job then reached 0 active processes within 5 s without `TerminateJobObject`.

| ID | Requirement | Test | Green only if |
|---|---|---|---|
| HR2-1 | R4f, R5a, R5c | `test_client_lists_and_calls` | Per export, the helper runs a small client program with a limit of 90 s. It starts the command through the SDK's `stdio_client` and `ClientSession` (discovery limit set to 60 s), passes its own standard error on, and prints what it received as JSON; the test compares. Supported versions are exactly `PROTOCOL_VERSION`; there are tools but no prompts or resources; the listing has no further page and exactly `kb_search` and `kb_read` with the merged schemas of one string. Complete ordered hit lists, with the success flag, exact excerpts and targets of 32 hex digits: "spare key" gives only `demo-alpha` line 2; "겨울 담요" gives only `demo-beta` line 2; "winter sail cover" gives only `demo-delta` line 1 on A and exactly `{"hits": []}` on B. The first target reads exactly `demo-alpha` lines 1 to 5, with LF separators and the blank third line. The client ends naturally with exit 0 and empty standard error |
| HR2-2 | R4f | `test_refused_folder_ends_the_process`, `test_admission_comes_before_the_streams` | Process, standard input open and silent: `--help` as a missing folder in the empty working folder, A with one byte of `export.jsonl` changed, A with one byte of `allowlist.json` changed, and the valid foreign export of HR1-13 each end naturally with exit 1, all of standard error equal to the exact ASCII `EXPORT_MISMATCH` line plus one Windows newline, and empty standard output. In process, `admit`, `stdio_server`, `Session` and the SDK's `Server.run` are replaced by recorders, and the `stdio_server` factory call and the context entry are recorded separately: a refusal gives one admission and neither stdio event; a success gives one admission, then one factory call and one context entry, then a session on the identical snapshot and a run on the identical streams |
| HR2-3 | Arguments | `test_wrong_arguments_end_the_process` | With no argument, and with a missing folder followed by a second argument, standard input open and silent: natural end with exit 2, all of standard error equal to the exact ASCII `INVALID_REQUEST` line plus one Windows newline, empty standard output |
| HR2-4 | Wire, end of input | `test_session_ends_with_its_input` | On A, discovery and the search "겨울 담요" are answered. Each answer ends in LF and holds no CR; the search answer holds the UTF-8 bytes of `겨울 담요는 파란 상자에 보관한다.` although the environment asks for ASCII. The child still runs; when standard input is closed it ends naturally with exit 0, no further byte on standard output and an empty standard error |
| HR2-5 | R5b, R5e, R9b | `test_each_start_has_its_own_session` | First start on A: a search with an extra argument is the error `INVALID_PARAMS` with "Invalid link request."; three searches give the exact "spare key" hit; the fourth is a refusal equal to the full merged `SEARCH_LIMIT` code-and-message object, with the error flag set; the first target still reads the exact text. Second start on A: that target is a refusal equal to the full merged `UNKNOWN_TARGET` code-and-message object, with the error flag set; a new search gives the exact hit, and its own target reads the exact text |
| HR2-6 | R5f | `test_process_opens_nothing_for_writing` | See "Observer" below |
| HR2-7 | Processes | `test_process_leaves_nothing_running` | After an answered search on A, while the child lives, `psutil` reads the internet sockets of every process in the job. At this post-answer snapshot no process in the job has an internet listener; the product interpreter has no internet sockets or only the connected `asyncio` loopback pair; any internet connection elsewhere in the job has `127.0.0.1` at both ends. An incomplete or failed inspection fails the test. After the input closes the end is natural. **Plant,** a test of its own beside it, `test_helper_ends_a_stuck_tree`: a synthetic parent starts a nested child, both ignore their input, and the parent reports both process IDs. At that handshake the test captures PID and creation time of both; only then a limit of 3 s starts. At its `TimeoutError` it verifies that both are still live; the helper's end block must then leave the job empty, and `psutil.wait_procs` corroborates that both recorded identities are gone |
| HR2-8 | Error of the process | `test_unexpected_error_is_one_line` | In the test process, a `RuntimeError` with a marker is raised once by `admit` and once by `Server.run` after a replaced `stdio_server` was entered. `main` returns 1 both times, standard error is exactly the `INTERNAL` line without marker or traceback, standard output is empty, and in the second case the replaced context was left |
| HR2-9 | R11a | `test_no_other_command_is_shipped`, and existing tests unedited | New control: `[project.scripts]` is exactly `{"cognia": "cognia.cli.main:main"}`. Existing: `test_wheel_excludes_link_files`, `test_shipped_modules_import_no_link_module`, `test_real_wheel_has_no_link_module`, `test_imp7_release_db_inventory`, `test_g1_imports`, `test_g1_freezes`, `test_readme_examples_parse_with_the_real_cli` and all of `tests/mcp/test_hermes_link.py` |

**Observer (HR2-6).** A child with the same flags, environment and empty working folder installs `sys.addaudithook`, then imports `cognia` and runs the module by name as `__main__` with the real argument. It prints its record as one line on standard error in a `finally` block, when the SDK has given the streams back. Over start, discovery, search, read and end:

- the exchange succeeds, the natural end has exit 0, and `cognia` came from this checkout;
- no path is opened with a writing mode or flag. The one writing `open` allowed is that of an integer descriptor, the SDK's wrap of its copy of standard output;
- no event creates, renames, links, truncates or removes a file or folder, and none starts a process;
- SQLite was connected, and only to `:memory:` (its in-memory temp storage is HR1-10);
- every `socket.bind` and `socket.connect` has `127.0.0.1`. `asyncio` on Windows makes its own pair that way, with a listener for a moment; the claim is therefore "no listener after an answer" (HR2-7), not "never one";
- names and bytes in the export folder and the working folder equal the baseline taken before the start.

Plant, a control of its own in its own folder, `test_observer_reports_writes`: the same observer on a synthetic module reports its written file, its new folder and its process start, and the comparison reports the change. **Limit:** audit events show what Python code asks for from the installation of the hook on, not what an extension does on its own.

**Guards searched; none needs an edit.** `tests/storage/test_namespace.py` scans this module too and keeps its one entry, since no `sqlite3.connect` is added. `tests/qualification/test_g1.py` allows a surface the new imports. The wheel pattern covers the module; tests are not packaged. The tool count stays two. No inventory of test files or documents was found that the new file would enter. If the full suite shows a guard that this list missed, the lane stops and reports it.

#### Test run and clean-up

From the worktree `<W>`, with `PYTHONPATH=<W>/src`, `PYTHONDONTWRITEBYTECODE=1`, the absolute path of the project interpreter as `<PY>` and a new scratch folder name `<TMP>` per run:

`<PY> -m pytest -q --rootdir <W> --basetemp <TMP> <W>/tests/mcp/test_hermes_link_process.py <W>/tests/mcp/test_hermes_link.py <W>/tests/application/test_hermes_link.py <W>/tests/integration/test_hermes_link_contract.py <W>/tests/storage/test_namespace.py <W>/tests/qualification/test_g1.py <W>/tests/kb_user/test_readme.py`

Harness files stand only in `<TMP>`. Whoever runs it removes `<TMP>` afterwards and checks that it is gone, after success and after failure; only such a run is clean-up evidence. Runs through the lane tools set no `--basetemp`; pytest then keeps up to three temporary trees, or the repository falls back to the worktree's `.pytest_cache`. The lane's result records this retention.

Cost: 15 starts by the helper, two of which start a server in turn, and one wait of 3 s. Target 60 s for the new file, not measured; the lane reports starts and time. The full non-live suite runs once on the host before the first formal review, with the same interpreter, checkout imports, disabled bytecode writes, a fresh `--basetemp` and the same removal check. No shipped file changes; a later release candidate still gets its release checks.

## Limits for later slices

A launcher must be able to close stdin or end its owned process tree because a running session can wait for input closure when it unwinds. A second start on the same folder is allowed and has its own budget, so one server per question (R9a) is the launcher's work, and so is checking the interpreter, import folders, startup hooks and flags. Withdrawal must close or refuse a running session before its next result (backlog 103).

After the merge the lead updates backlog 102 (the start exists) and leaves 103 open.

## Answered by the lead (2026-12-30)

- **Q-B1: yes.** The module start `python -m cognia.mcp.hermes_link FOLDER`, from the checkout and with the flags under "Command", is the only public form; no console script and no `cognia` subcommand, because the merged HL0-2 and HR1-14 forbid a shipped module that names a link module.
- **Q-B2: yes.** The start comes before withdrawal; withdrawal (backlog 103) stays its own slice and stays required before real text.
