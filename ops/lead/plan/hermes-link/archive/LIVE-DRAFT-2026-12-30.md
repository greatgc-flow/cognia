# Draft of the live part, as reviewed on 2026-12-30

Not in force. This is the text that `review-scope2/REVIEW.md` checked (75/100), moved out of DESIGN and PLAN word for word; only heading levels and links are adjusted. It is the input for the open design; the conditions that design has to meet are in [DESIGN](../DESIGN.md#open-part-live-runs). Line numbers are those the review cites.


## DESIGN, lines 49 to 90

### Folders and who acts

Nothing on the PC is set up: no account, firewall rule, access list, Windows feature or administrator right. There are two disposable roots. Each is made by the link itself as a new folder.

**Host root**, for the trial `_pkg/hermes-link` of the workspace:

| Folder | Content | In the Sandbox |
|---|---|---|
| `package/` | `runtime/` (copies of Python with the link code and of Hermes with its Python), and `package.json`, written last, with the size and SHA-256 of every file and the `context` of the model | read-only |
| `request/` | Model requests of the guest | writable |
| `reply/` | Answers of the relay | read-only |
| `out/` | `results.jsonl` and `end.json` | writable |
| `host/` | `root.json`, lock, the generated Sandbox file, model command, relay log without texts, `report.json` | not mapped |

**Link root** `R`, on the Sandbox's own disk in live runs and in the temporary folder of a test offline. It never lies in the host root:

| Folder | Content | Written by |
|---|---|---|
| `control/` | `root.json`, record, operator lock | lifecycle |
| `profile/` | Rendered Hermes profile | `prepare` |
| `export/` | The one admitted set | lifecycle |
| `work/` | Session folders, temp, results | launcher and linked programs |

`<RUNTIME>` is `package/runtime`, used where it lies. Closing the Sandbox removes the link root with everything the linked programs wrote on its disk.

| Who | Does |
|---|---|
| Owner | Decides Q10. Types nothing. During a live run a Sandbox window is open, which he leaves alone |
| Agent as operator | Runs the commands below, holds `heavy.lock` during every live run, and reads only `report.json` and `results.jsonl` |

| Command | Effect |
|---|---|
| `python -m cognia.system.hermes_link.live build --host-root H --sources FILE` | Host. Makes the host root and fills `package/`. `FILE` is JSON with the folders `python`, `packages`, `cognia`, `hermes`, `hermes_python`, `hermes_packages`, and for M2 `model_command`, an argument list with `<PORT>`, and `context`. Model server and model are used where they are |
| `... live start --host-root H --run s0\|h0\|m1\|m2` | Host. Checks package and memory, writes the Sandbox file, empties `request/`, `reply/` and `out/`, starts the Sandbox and for S0 and M2 the relay, waits for the end, writes the report. The other end of the relay is the model server for M2 and `stand_in.py` for S0 |
| `... live discard --host-root H` | Host. Deletes the host root |
| `python -m cognia.system.hermes_link.guest --run s0\|h0\|m1\|m2` | Sandbox, started by the logon command. Probes the boundary, runs the commands below, copies the results to `out/`, shuts the Sandbox down |
| `python -m cognia.system.hermes_link.main prepare --root R --runtime P --variant stand_in\|model --port N --context N` | Makes the link root, renders the profile, writes a disabled record with floor 0. A second call on its own closed root renders again |
| `... main close`, `purge`, `install SET`, `publish SET`, each with `--root R` | One step of Replacement |
| `... main trial --root R [--only ID]` | Runs the cases of the admitted set, results to `work/results.jsonl`. Live only |
| `python -m cognia.mcp.hermes_link_main --root R` | The MCP server, started by Hermes |

Exit code 0 means done, 3 refused with a code from the table below.

## DESIGN, lines 94 to 99

`root.py` is the only code that makes, checks, empties and deletes a root. It serves both kinds.

- **Make.** The parent exists, the folder does not; it is made in one exclusive call. `root.json` then gets the kind, a random ID and the volume and file number of the folder. An existing folder is never adopted. A folder without a valid `root.json` is refused; if an interrupted start left it empty, the operator removes it.
- **Check**, before every command and again before every deletion: `R` is absolute, on a fixed local drive, with no `.git` in itself or a parent. `root.json` fits the folder, so a copied or exchanged root is refused. Neither the root, a parent nor a managed folder is a reparse point. At the top lie only the names of the table. Any deviation gives `ROOT_UNSAFE`, and nothing is changed.
- **Empty.** Only inside a managed folder. A link is deleted, its target is not touched. What lies inside a managed folder counts as disposable; what lies beside one is foreign and stops the command.
- **Delete.** Under the lock and with no live process of the link. Managed folders first, `root.json` last, then the empty root. An interrupted deletion can be repeated.

## DESIGN, lines 116 to 118

| `request/<NNNN>.json`, `reply/<NNNN>.json` | guest, relay | relay, guest | Relay |
| `out/end.json` | guest | host | `run`, `package` (SHA-256 of `package.json`), `state` (`complete` or `failed`), `codes`, `checks` (list of `id`, `pass`: the probe, and what the run of [PLAN](../PLAN.md#live-runs) asks for beside its cases), `cases_expected`, `cases_done`, `cases_passed`. Absent after an interrupted run |
| `host/report.json` | live | agent | The fields of `end.json`, `state` (Report), `requests`, `least_free_commit`, `model_ended`, `text` |

## DESIGN, lines 130 to 130

| live | `PACKAGE_INVALID`, `SANDBOX_BUSY`, `LOW_MEMORY`, `RELAY_REFUSED`, `RELAY_LIMIT`, `RUN_TIMEOUT`, `OUTPUT_UNEXPECTED`, `PROBE_FAILED` | `live` and `guest` |

## DESIGN, lines 136 to 184

### Boundary

**Live runs happen inside Windows Sandbox.** The Sandbox is a small virtual machine that Windows makes and removes as a whole. Host drives do not exist in it except the mapped folders. `live start` writes this file itself and opens it with `WindowsSandbox.exe`; the operator edits nothing. The four folders appear in `hermes-link` at the top of the Sandbox's system drive, and the link root is made in `hermes-link-root` beside it.

```xml
<Configuration>
  <Networking>Disable</Networking> <vGPU>Disable</vGPU>
  <AudioInput>Disable</AudioInput> <VideoInput>Disable</VideoInput>
  <PrinterRedirection>Disable</PrinterRedirection> <ClipboardRedirection>Disable</ClipboardRedirection>
  <ProtectedClient>Enable</ProtectedClient> <MemoryInMB>4096</MemoryInMB>
  <MappedFolders>package and reply with ReadOnly true, request and out with ReadOnly false</MappedFolders>
  <LogonCommand>the command `guest --run` with the Python of package/runtime</LogonCommand>
</Configuration>
```

- **How the launcher knows.** Its command reads three things and needs all of them: the account of its own process is `WDAGUtilityAccount`, the built-in account under which programs in the Sandbox run and which is switched off on this PC; no address but loopback exists; the only fixed drive is the system drive. Otherwise it gives `OUTSIDE_SANDBOX` before it starts anything. No argument, variable or file changes these readings. Tests hand invented readings to the Python function; the command line has no such way.
- **What the launcher cannot know** and what rests on the generated file: that clipboard, printer, microphone and camera are off, and which host folders lie behind the mapped names. That `live start` was used and not a file of somebody's own, and that nobody calls the Python functions directly with Hermes in them, remains the operator's word.
- **Probe from inside**, before any other step of every live run. The three readings above; a direct IPv4 and a direct IPv6 attempt to a documentation address fail as unreachable, where a mere timeout does not count, and a loopback connection works; a write to `package/` and to `reply/` fails, and one to `request/` and to `out/` works. A single miss gives `PROBE_FAILED`, and Hermes is not started. This matters also because a misspelled value in the Sandbox file could leave a default on, and the default for networking is on.
- **Trusted on the host:** `live`, the relay and the model server. They run with the rights of the operator's account. They get no path, address, command or model name from the Sandbox.
- **Known from Microsoft's documentation, not tried here:** the behavior of the settings, that a mapped folder must exist, that written files stay on the host. **Open until S0:** the start without administrator rights, the shutdown from inside, `wsb list` and `wsb stop` for an instance started from a file, Protected Client together with mapped folders, and that both Pythons run from a read-only folder without the runtime libraries of the PC. If only Protected Client fails, S0 is repeated with it off, and the report says so.

**Real text** needs a boundary design of its own with its requirements, score, evidence and the owner's own yes; until then `NOT_INVENTED` refuses it at every entry. This Sandbox is the first candidate and what the trial measures is its input. It is not yet that boundary: exports staged on the host, the relay files, settings of the PC (hibernation, error reports, search indexing, restore points, backup and sync) and what the Sandbox leaves on the disk are open. The withdrawn administrator kit is in the [archive](KIT-2026-12-30.md).

#### Relay

The model needs the graphics card and up to about 19 GiB of memory (measured in the Hermes trial), so it stays on the host. With networking off, files are the way in and out.

1. In the Sandbox `relay.py guest` is the endpoint on loopback, in the place of the model server: `GET /health` and `POST /v1/chat/completions`, and 404 for any other route, which Hermes accepts when it probes for the kind of server. It writes one request at a time as `request/<NNNN>.json`, first under another name and then renamed, and waits for `reply/<NNNN>.json`.
2. On the host `relay.py host` waits for exactly the next number. It never lists the folder and opens no other name. The file must be an ordinary file, no link, and within the size; it checks the content and builds a new request to the one numeric loopback address of its own model server, without proxy or redirect. It writes the reply only to `reply/`, which the Sandbox cannot write.

| Limit | Value |
|---|---|
| Request | 1 MiB, as in the stand-in server of the Hermes trial |
| Reply | 256 KiB |
| Requests per run | 256: 14 cases with at most 16 calls, and 32 to spare |
| Time per request | `QUESTION_SECONDS` |
| Everything in `request/` and `out/` | 300 MiB, checked once a second |

A request is a JSON object without double keys that has only `model`, `messages`, `tools`, `tool_choice`, `stream`, `temperature`, `max_tokens`, `max_completion_tokens` and `reasoning_effort`. Messages have only role, text content, tool calls and tool call ID; a content part of another type is refused, because a model server may fetch an image address or a file named there. The tools are exactly the two of the link. The host sets the model name and `stream: false` itself and caps the tokens. H0 shows whether Hermes sends another field; adding one is a reviewed change of this list. Anything else ends the run with `RELAY_REFUSED`, too many or too much with `RELAY_LIMIT`.

**What the relay exposes:** the chat template, tokenizer and JSON parser of the model server to strings from the Sandbox; computing time and memory of the PC up to the limits; up to 300 MiB of disk; and the request texts as files on the host until `discard`. A mapped writable folder is itself a surface of Windows. Reviewing the strings is not possible: whatever is in the Sandbox can reach the model and nothing else.

| Other way | Why not |
|---|---|
| Networking on | The Sandbox then reaches the internal network and the internet; closing all but one port needs a firewall rule and an administrator |
| Hypervisor socket | Needs a registered service in the machine's registry, so an administrator |
| Commands of `wsb exec` | Return only an exit code |
| One mapped folder for both directions | Simpler by one line, but the Sandbox could place a link where the host writes. Two one-way folders remove that |
| Model inside the Sandbox | No relay at all, but it would need about 19 GiB in the guest and a graphics card through vGPU, which is unproved and widens the surface. A small model on the processor would test another model than the one meant |

## DESIGN, lines 195 to 206

### Processes and checks

- **Network.** Configure only the numeric loopback model endpoint, clear inherited proxies and disable web and hostname tools. In a live run the Sandbox has no adapter, which the probe measures (Boundary). There is therefore no sampling of connections.
- **Endpoint.** In the place of the model server the launcher starts one of two programs of the link, chosen by `prepare --variant`: `stand_in.py`, a scripted endpoint of the standard library, or `relay.py guest`. There is no free command. The stand-in refuses a request whose tools are not exactly the two, then asks for one search, one read of the first hit, and cites it, or replies `NOT FOUND` without a hit.
- **Processes.** The launcher holds two Job Objects: one for the endpoint, which stays for all questions of a start, and a new one per question for Hermes, its gateway and the MCP server. Processes are created as Job members, as `src/cognia/lab/engines/_windows_job.py` already does, with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` and without breakaway. The launcher owns the sole non-inheritable handles, so its exit ends both Jobs. A failed Job assignment starts nothing. A Job can name the processes in it.
- **Ready model.** The launcher starts Hermes only when `model_pid` listens on the port and `GET /health` there answers 200. After `MODEL_READY_SECONDS` it gives `LINK ERROR` with `MODEL_NOT_READY` and ends. The time of a question starts after that.
- **One session per question.** For each question the launcher makes a new session folder with a new Hermes home, puts its name into `session.json`, runs Hermes once and closes the question's Job. Hermes starts the MCP server, so the launcher has no handle to it. The server first creates `server.json` exclusively, so a second start for the same question refuses and the search count cannot begin again. The launcher opens that process, checks that it is in the question's Job, and waits on it. If the server ends while Hermes still runs, the launcher allows 5 seconds for a normal end, or none after a refusal, and closes the Job. A refusal also ends the endpoint and the launcher.
- **Profile.** `profile.py` renders the three files. Nothing prevents an edit; the guard finds one by the digest. Hermes reads its settings from its home, so the launcher copies `config.yaml` there; the guard compares that copy too. The port is fixed when the profile is rendered.
- **Result check.** At startup and immediately before returning any result, the server reads the control record itself and calls one guard hook, a callable that gets `start` or `result` and returns nothing or a code. Beside its own record it compares the digests of the export files with those it admitted. The hook checks the profile digest and the copy in the session's home, and that the listener at the numeric loopback endpoint is `model_pid`. On a mismatch, unreadable state or an error in the hook, the server records the code, sends no result and exits. Between calls Hermes may still use text it already received.
- **Checks and readers.** Decisions on readings are plain functions that tests feed with invented readings. The functions that read Windows are kept in one module, `readers.py`, and are written last. The start check is a callable that returns the refusing code or nothing.
- **Outside writes.** The programs get home, temp and application data inside the session folder. In a live run everything else they write lies on the Sandbox's disk and goes with it. On the host, `live` accepts in `out/` only `results.jsonl` and `end.json`, at most 1 MiB each and with exactly the fields above; anything else there gives `OUTPUT_UNEXPECTED`.
- **Host side.** `live start` refuses a second Sandbox (`SANDBOX_BUSY`). For M2 it starts the model server in a Job of its own, waits for `/health` and requires that this process alone listens on the port and only on loopback. It needs 8 GiB of free commit for a run without the model and 28 GiB with it (24 as in the Hermes trial and 4 for the Sandbox), reads it once a second and stops the run below 4 GiB (`LOW_MEMORY`). At the time limit it stops the Sandbox instance that it started, by ID. In every case it ends relay and model and notes that they are gone.

## DESIGN, lines 216 to 226

#### Report

Every live run gets one state, and only `complete` allows a clean sentence. `live` decides it from `end.json`, the results and its own readings; it never takes a missing value as good.

| State | When | `text`, word for word |
|---|---|---|
| `complete` | Every expected check and case ran and passed, no code, relay and model gone | `Run <RUN>, package <ID>: complete, <N> of <N> cases passed. Inside the Sandbox no network adapter but loopback was found, the two direct connection attempts failed, and the two read-only folders refused a write. Nothing beyond these checks was measured.` |
| `failed` | A check, case or limit failed | `Run <RUN>, package <ID>: failed with <CODES>, <P> of <N> cases passed. This run is no evidence for the link or its isolation.` |
| `interrupted` | `end.json` is missing, incomplete or of another run | `Run <RUN>, package <ID>: interrupted. Finished cases are kept for diagnosis only. This run is no evidence for the link or its isolation.` |

S0 has no cases and leaves the case count out. After `discard`: `The host root and the files known to be in it are gone.` Traces that Windows itself keeps, such as pagefile or event log, are not covered. No output holds a question, an answer or a path of the PC, also not in an error.

## DESIGN, lines 253 to 253

- **Runtime.** `runtime/python/` and `runtime/hermes_python/` are the two base Pythons (`python`, `hermes_python`), each with its packages in `Lib/site-packages` in place of what lies there. From `packages` come only the distributions that `cognia` requires without extras, followed through their metadata (about 92 MB instead of 4.4 GB), and beside them `cognia` as the wheel lays it out, plus the link files. From `hermes_packages` come all. In both, a distribution with `direct_url.json` (an editable or local install) is left out with every file that its `RECORD` names. `runtime/hermes/` is the Hermes program tree. Repository data, caches and `.env` files are left out. A virtual environment alone would not run, because its base Python lies outside `runtime/`. The copy leaves the owner's own Hermes untouched and is mapped into the Sandbox as it is. The copy compiles the Python files of both trees, because Hermes allows its gateway 60 seconds to start.

## PLAN, lines 189 to 189

| HL3B-12 | R7c | Hermes interface, runtime | `test_runtime_copy_takes_only_the_program` | module missing | From invented source folders the copy has the layout of DESIGN and none of the planted `.env`, `.git` and cache files. In both package folders an invented editable distribution and its `.pth` are missing; of Cognia’s, a required package and one that it requires are there, and one that only an extra names is not. The source folders are unchanged. |

## PLAN, lines 192 to 192

| HL3B-16 | R6c, R7a | Roots | `test_deleting_a_root_can_be_repeated` | module missing | Killed after each single deletion, a second call finishes, and a separate walk finds nothing of the root and everything around it and behind its links unchanged. With a live process of the link nothing is deleted. |

## PLAN, lines 221 to 241

#### Lane HL5: Sandbox and relay

| Item | Content |
|---|---|
| Owned | `src/cognia/system/hermes_link/live.py`, `src/cognia/system/hermes_link/guest.py`, `src/cognia/system/hermes_link/relay.py`, `tests/system/test_hermes_link_live.py`, `tests/system/test_hermes_link_guest.py`, `tests/system/test_hermes_link_relay.py` |
| Work | The host commands, the generated Sandbox file, the probe from inside with the steps of each live run, both halves of the relay, and the report (DESIGN, Boundary, Relay, Host side, Report). |
| Seams | Roots, runtime copy, boundary decision and `stand_in.py` come from HL3B, the Job from `launch_windows` as it is today. The commands of HL4 are called as processes by `COMMANDS` of the contract, so HL4 need not be merged. Program names, readings and clock are arguments. Contract: `RELAY`, `SANDBOX`, `REPORT_TEXT`, `COMMANDS`, `FILES`, `CODES`. |
| Limits | The tests start no Sandbox, Hermes or model; a small program stands for `WindowsSandbox.exe` and `wsb`. What only the Sandbox can show is left to S0. |

| ID | Clause | Design | Test | Red because | Oracle: green only if |
|---|---|---|---|---|---|
| HL5-1 | R8a, R12a, R12c | Boundary | `test_sandbox_file_is_exactly_the_agreed_one` | module missing | Read as XML, also with `&` and Korean in the path, the file has the settings and the four folders with their rights that the test lists by hand, no other element, and no folder above or beside them. |
| HL5-2 | R8a, R12a | Boundary | `test_probe_fails_on_each_miss` | module missing | Good readings pass. A connection that succeeds, one that only times out, a dead loopback, a write to `package/` or `reply/` that works, one to `request/` or `out/` that fails, and each missing reading fail with `PROBE_FAILED`, and no command of the link is called. |
| HL5-3 | R8g | Relay | `test_relay_refuses_all_but_a_chat_request` | module missing | One case each: unknown field, double key, image or file part, a third tool, a missing tool, another role, wrong types, deep nesting, no JSON, one byte too much. The stand-in behind the relay has seen none of them. A right request arrives with the host's model name and `stream: false`, whatever it said. |
| HL5-4 | R8g | Relay | `test_relay_opens_only_the_next_number` | module missing | With a link, a folder, other names, a later number and a half-written file in `request/`, nothing is answered but the next complete ordinary file. The content of the link's target reaches neither stand-in nor reply. In `reply/` stand only the expected names. |
| HL5-5 | R8g | Relay | `test_relay_limits_end_the_run` | module missing | Request 257, a reply above its size, too much in the writable folders, a silent and a crashed model server each end the run with their code and no further reply. The values equal `RELAY`. |
| HL5-6 | R8g | Relay | `test_relay_round_trip` | module missing | Both halves as two processes with only the two folders between them: Korean text, tool calls and a long reply come back equal, `/health` answers, another route gives 404. |
| HL5-7 | R7a, R7c | Folders, Roots | `test_only_a_whole_package_is_started` | module missing | A build killed after each file, or a package with a changed, missing or extra file, gives `PACKAGE_INVALID` and no start. A new build completes. A foreign host root is unchanged by `build`, `start` and `discard`. |
| HL5-8 | R7c, R12a | Report, Outside writes | `test_report_says_only_what_was_measured` | module missing | For complete, failed, missing, cut and foreign `end.json`, a missing case, a missing check, and an unexpected file, field or size in `out/`: state, code and the whole text equal hand-written ones. Only the complete one has a sentence about the Sandbox. A planted path, question and answer are in no output, errors included. |
| HL5-9 | R8d | Host side | `test_host_programs_end_with_the_command` | module missing | After a normal end, a time limit and a kill of `live`, stand-in model and relay are gone. Only the Sandbox instance that was not there before is stopped, by its ID; with one running before, the start gives `SANDBOX_BUSY`. A model server on a wildcard address, or another process on its port, starts no Sandbox. |
| HL5-10 | R8d | Host side | `test_low_memory_stops_the_run` | module missing | Readings of 1 byte below the start value refuse the start; a fall below 4 GiB in the middle ends the run; an unreadable value does both. The real reader gives a positive number not above the commit limit that the test reads another way. |

## PLAN, lines 256 to 269

### Live runs

All need the yes to Q10, invented sets, and `heavy.lock` held by the agent who starts them. They run one after another in this order, and a failure goes back to its lane before the next. Hermes and a model are started in no other place. The limits of time are estimates; S0 and H0 correct them.

| Run | Clauses | Starts after | Limit | In the Sandbox | Passes if |
|---|---|---|---|---|---|
| S0 | R7c, R8a, R8g, R12a, R12c | HL3B, HL5 | 10 min | No Hermes, no model; `stand_in.py` on the host behind the relay | It starts from the normal account without a prompt for rights. The probe passes. Both Pythons start from `package/` and import `cognia`, `hermes_cli` and `mcp`, with `sys.prefix` and every loaded file below `package/`. Three requests come back equal and one with an unknown field ends as refused in a second start, whose state is `failed`. After each the Sandbox closes itself, and a third start that is made to hang is stopped from the host within a minute. Start time, memory and time per relayed request are noted. |
| H0 | R8c, R9a | S0, HL4 | 20 min | Set A with the stand-in | Both cases pass, each with a new home, no second attempt and one server start. The fields of Hermes' requests are listed by name and are all in `RELAY`. Times are noted. |
| M1 | R5a, R6b, R6c, R6e, R7a, R8b, R8c, R8d, R9a | H0 | 60 min | `A-full`, Close, Purge, B, with the stand-in; then a forced exit | Completed part: all four cases pass, the fact withdrawn from A is not found in B, both folders are empty after the purge, and the slowest server start with `A-full` is within 15 seconds. Separate part, checks of its own and no cases: the launcher is ended by process ID after the server of a question has started and before its result; every recorded process is then gone, Purge leaves both folders empty, and the link stays closed. If the question was already finished, the exercise is repeated, at most three times, and otherwise fails. |
| M2 | R8a, R8d, R8e, R8g, R9b, R9c, R9d, R9e | M1 | 120 min | Set `cases` with the local model over the relay | One control case runs first and alone. Only if it passes within `QUESTION_SECONDS`, the other 13 follow. All 14 pass. Relay and model are gone at the end. |

There is no run M3: the exports of the maintainer are compared offline in HL6. A live run with them would need text in the link that the generator did not build.

Before `live discard` the lead copies the state, text and times of `report.json` into the record. After the last run `discard` removes the host root. The owner types nothing.

## PLAN, lines 326 to 328

### Slots

All runs are `NOT_RUN`. S0, H0 and M1 need 8 GiB of free commit at the start, M2 28 GiB; when this was written about 20 GiB were free, so M2 needs other programs closed. Every run stops below 4 GiB; `live` reads this once a second. The H2 repeat took 856 seconds end to end for 11 cases (`hermes-trial/STEP4.md:74`), which gives about 18 minutes for 14 cases without Sandbox and relay; the cap of 420 seconds per case gives 98 minutes. The limit of 120 minutes adds start and end to that. Reuse the trial model at low effort and eight threads.
