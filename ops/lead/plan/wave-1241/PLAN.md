# Wave 1241 implementation plan

Use dev cc89b04 plus staged approved FOLDER. References and focused paths are relative to the product worktree. Finish the FOLDER full-suite gate, merge, push and handover before L7. Finish L7, merge, push and handover before L6. No parallel implementation in these two lanes. Each lane has its own independent package score. Implementation starts at 91 or above. Use one test/docs reviewer for L7 and two code reviewers for L6. The lead owns integration and the merge suite.

For red and green, set `PYTHONPATH` to the worktree's `src` and run `python -B -m pytest -q -p no:cacheprovider -m "not live"` with just the named files from that worktree. Observe the specified red causes before the green step. Re-run the same paths after any refactor. Use the existing private `publication_root` fixture and invented data throughout.

## Lanes

### FOLDER — lane L4: add a whole folder

Merged handover for the open lanes. Approved in `product/`, and lead merge still awaits the full suite. L7 consumes root-only and single-file ingest plus the shipped result and deadline. Preserve `tests/kb_user/test_folder.py` and the deadline controls.

### BACKUP — lane L3: backup, restore and rebind

Merged in dev. L7 consumes the shipped manifest, explicit rebind and direct-rename behavior. Keep the recovery, retained-history and authorization coverage in `tests/kb_user/test_backup.py`.

### README — lane L7: install, find a note and recover it

Merged in dev `8913d81` (4,111 passed, 9 skipped). HONEST keeps `README.md` and `tests/kb_user/test_readme.py` unchanged.

| Item | Paths |
|---|---|
| Owned | `tests/kb_user/test_readme.py`, `README.md` |

`README.md` gets only the exact replacement in DESIGN. No CLI changes.

**Today.** `README.md:10–43` has a manual single-file path. `tests/kb_user/test_quickstart.py:14–57` reads and runs it. Actual setup, root-only ingest and recovery are present at `src/cognia/cli/product.py:29,55–60,146–187` and `src/cognia/cli/evidence.py:37–44,412–440`. The staged text has no `bat` workflow or MCP `json` example.

| Red test | Fixture, expected red and acceptance |
|---|---|
| `test_readme_examples_parse_with_the_real_cli` | Read the worktree README using `Path(__file__).resolve().parents[2]` and UTF-8. Extract line-anchored `bat` and `json` fences in document order. Today the required `bat` fences are absent. Require all README Cognia lines in those fences, including repeats, in this operation order: setup, capture, search, serve, backup, restore, rebind, search, rebind, search, embed, search. Require one MCP entry and parse it as `mcp`. Use `make_parser().parse_known_args` for each real argument vector, reject leftovers and check key options described below. The `console` fence stays under the existing test. |
| `test_readme_rejects_invalid_cli_examples` | Use the same README fixture and extractor. Before edits it is red at the missing `bat` fence. On the candidate, first validate the original and then mutate only in memory. Append `--bogus-readme-option` to the actual root-only ingest line, and separately move the JSON `--data-root` pair after `kb mcp`. Expect the checker to reject each with its offending command and leftover args. This catches a checker that accepts partial parses or silently drops examples. |
| `test_readme_quickstart_finds_a_note_after_restore_and_move` | The README workflow extractor is red at the missing `bat` fence today. Use a fresh private `publication_root` with an empty registry and an absent config under an existing private operator directory, following `tests/kb_user/test_backup.py:52–63`. Replay the extracted setup, select, note, bulk ingest, search, backup, restore, rebind, restored search, rename, second rebind and final search in order. Assert setup selects the two expected folders, the first add produces an `added` row and count 1, every search returns the same one source/ref for the sample note, backup has the manifest and disclosure, restore leaves the config unchanged until rebind, and the two rebinds report the selected new roots. Also check the restored document bytes and that the original is still present. |

**Green step.** Add a small shared extractor/checker in the new test file. Process nonblank fenced lines individually. Expand the literal `%USERPROFILE%` to the injected fixture root before tokenizing Cognia lines with `shlex.split`. Use `root.as_posix()` for the injected prefix, then convert example Windows path separators to host separators in path operands. The literal commands use double quotes for paths and no shell operators on Cognia lines. Strip the executable token before parser entry. Parse the single JSON block via `json.loads` and require `mcpServers.cognia.command` to end in `\.venv\Scripts\cognia.exe`. Require args as a list of strings with global `--data-root` first, the Windows service path second and `["kb", "mcp"]` last. Feed args directly to the real parser. For `serve` check the selected function, port 8765 and disabled runtime install. For other parsed commands check root ID `documents`, both single-file options absent on the folder call, default `fts` on the ordinary searches, `meaning` on the optional search, restored rebind without `--from` and rename rebind with the old service path. Validate the non-Cognia `bat` lines against the exact forms in DESIGN. The replay models `set` via `monkeypatch.setenv`, `echo` by writing the documented ASCII bytes plus CRLF, and `ren` via `Path.rename` to an absent sibling. Replay Cognia lines through real `main`, with JSON, return-code and stderr assertions. Installation, web launch and model commands have their package or parser checks here. The MCP JSON is checked without contacting a client. Existing product tests cover the serving paths.

Capture the three reds on staged README. For green, the lane applies the DESIGN replacement word for word; if a command in it fails against the code, stop and report it to the lead instead of rewording it. Test and README are one candidate, reviewed and merged together. The test always reads the checked-in README by default. No external draft or skipped assertions in CI.

**Existing tests.** None should break or require edits. Keep the exact `console` block so `test_readme_folders_are_those_of_the_example_config` and `test_readme_commands_run` continue to pass unchanged in `tests/kb_user/test_quickstart.py:23–57`. If either regresses, report it to the lead.

**Exact focused paths:** `tests/kb_user/test_quickstart.py`, `tests/kb_user/test_readme.py`.

### HONEST — lane L6: show and prove the working commands

Merged in dev `4bf7472` (4,114 passed, 9 skipped, 237 s). Every lane of this wave is merged.

| Item | Paths |
|---|---|
| Owned | `src/cognia/cli/evidence.py`, `src/cognia/cli/product.py`, `tests/kb_user/test_help.py` |


**Today.** `src/cognia/cli/main.py:159–177,224–249` registers product routes before evidence routes. `src/cognia/cli/evidence.py:24–87` has no `help` command. Invoking it reaches argparse invalid choice, exit 2. `kb --help` exits 0 but usage includes `compile`, `proposal`, `approve`, `wiki`, `correct`, `audit` and `init`, with an actual init help row. Working evidence routes such as `search` and `doctor` lack rows. See ANALYSIS for each parser choice and its local policy result.

| Red test | Fixture, expected red and acceptance |
|---|---|
| `test_kb_help_forms_show_only_working_commands` | With `COGNIA_SERVICE_CONFIG` pointing at a synthetic absent file, first capture `kb --help` and assert the usage and help-row listings agree. Today unavailable names appear in usage and the lists differ. After the fix require bare `kb help` exit 0, identical stdout, no stderr, and no config or data-root creation by either form. Require the prerequisite summaries for embed and meaning search plus the supported trace kinds, and no hidden or relocate name in either listing. |
| `test_each_helped_command_has_a_working_sample` | Take advertised names from actual help text and compare to the sample map below. Today `kb help` fails with exit 2 before samples can run. On green require exactly the same keys as the displayed usage and rows before executing a sample. On a private configured home require the listed observables, successful exit and empty stderr, and require null error for each JSON success. |
| `test_help_rejects_a_newly_advertised_command_without_a_sample` | Wrap the real `product.register` in the test and append `commands.add_parser("future", help="synthetic command")` with `set_defaults(_kb_public=True)`. Both use the same normal registration and formatting paths as the green code. Today `kb help` fails with exit 2. On green, check that `future` appears in both listings and that the shared sample-key check fails with `missing samples: future` before execution. |

**Samples and order.** Use a single ordered map keyed by top-level help verb. Seed a fresh private `publication_root`, absent config, sandboxed registry and empty layout like the L7 fixture. Retain result IDs as ordinary local test state. Use real `main` or, for stdio only, the real child below.

| Key | Fixture and success oracle |
|---|---|
| help | `kb help` returns 0 and exactly the recorded help text. |
| setup | `kb setup <layout>` returns `OK`, creates the marker and names the new private service and documents folders. Select that service as `COGNIA_HOME` for this test. |
| ingest | Write `notes.txt` with `Store the receipts in the blue folder.` and ingest `--root-id documents`. Expect one `added`. Add `single.txt` containing `Check the lantern.` via `--root-id documents --relative-path single.txt --idempotency-key help-single`. Expect `ACCEPTED` and retain `data.job_id` and `data.source_ref`. |
| search | `kb search lantern` returns `OK` and exactly one hit for the captured single-file source. Keep its span `target`. Search `receipts` in the same sample and save the source ID from its only hit's `anchors[0].source.id` for the embed oracle. |
| job | `kb job status <job_id>` returns `OK` with `data.state=SUCCEEDED` and the same job ID. |
| trace | `kb trace <span_id> --kind span --revision <span_revision>` returns `OK` with that span root and the captured source node on a `parsed_from` edge. |
| read | `kb read <span_id> --revision <span_revision>` returns `OK` with that span ref and text containing `Check the lantern.`. |
| context | `kb context lantern` returns `OK` and a group containing the same passage. |
| capabilities | `kb capabilities` returns `OK` and `data.service_mode=evidence_only`. |
| doctor | `kb doctor` returns `OK`, `data.service_mode=evidence_only` and an FTS check. |
| reindex | `kb reindex` on the modern capture returns `OK` with `reindexed=[]`, `failed=[]` and `remaining=0`. Legacy recapture is already covered in `tests/cli/test_evidence.py`. |
| embed | In a test-only step after capture, append `semantic_profile = "e5-small"` to the last setup entry and close the config file. Patch only `LocalEvidence._open_embedder` to return a new `FakeEmbedder(LEXICON)` as in `tests/kb_user/test_backup.py:180–186`. `kb embed` returns `OK`, includes the receipts source in `embedded` and has `failed=[]` and `remaining=0`. Use the existing optional-mode regression for the unconfigured refusal. |
| mcp | Run `[sys.executable, "-B", "-m", "cognia.cli.main", "--data-root", str(service), "kb", "mcp"]` with `subprocess.run`, `stdin=DEVNULL`, captured stdout/stderr and a 15-second timeout. Start from a copy of `os.environ` (Windows needs `SYSTEMROOT`) and set the absolute worktree `src` as `PYTHONPATH`, the fixture config as `COGNIA_SERVICE_CONFIG` and a private fixture home as `HOME`, `USERPROFILE` and `LOCALAPPDATA`. Expect clean EOF, exit 0 and empty stdout/stderr. The existing `test_kb_mcp_serves_read_tools_only` checks the list. |
| remove | `kb remove --root-id documents --relative-path single.txt` returns `OK` and `data.removed=true`. Confirm a follow-up lantern search has no hits. |
| backup | `kb backup <sibling-backup>` returns `OK` with a positive file count and manifest at the requested destination. |
| restore | `kb restore <sibling-backup> <sibling-restored>` returns `OK` with restored `documents` and `service` paths. |
| rebind | With `--data-root <restored/service>` before `kb rebind`, expect `OK` and `data.rebound=true`. Search `receipts` on the restored service to confirm the remaining note is present. |

**Green step.** Implement the parser registration, metavar, summaries and local help route in DESIGN. Extract displayed usage from the initial usage paragraph of stdout, read its single brace-enclosed comma list, and read top-level rows from the positional-arguments block. Compare these lists in order and fail on duplicates. Compare their names as a set to the sample map keys, reporting sorted missing and surplus keys. That samples the actual user-facing parser output on every run. Validate real positive CLI output as above. Keep `init` and unavailable product routes parseable, and preserve child help and product JSON errors.

**Existing tests.** No expected break or edits. `tests/cli/test_product.py:114–148,203–234` must keep the compatibility forwarding and JSON checks, `tests/cli/test_kb_read.py:121–153` the MCP boundary, `tests/cli/test_kb_semantic.py:43–62` the optional-mode refusal, and `tests/kb_user/test_start_messages.py:113–123` the ingest child help wording. L6 fixes regressions in its two owned CLI files. L7's test and README stay valid because `kb --help` remains an argparse option and all command signatures stay in place.

**Exact focused paths:** `tests/kb_user/test_help.py`, `tests/cli/test_product.py`, `tests/cli/test_evidence.py`, `tests/cli/test_kb_read.py`, `tests/cli/test_kb_semantic.py`, `tests/kb_user/test_start_messages.py`.

## Scope cuts

- Leave hostile local mutation, power-loss and compound fault injection out of these lanes. The realistic local flow uses the existing safety and refusal suites.
- Keep the walkthrough to one account, one active knowledge base and a co-located layout. The normal backup and restore route already carries configured roots.
- Check install and upgrade instructions against package metadata and inspect serving commands with the parser. Package downloads, browser automation and client-specific MCP setup are outside this offline lane.
- Keep meaning quality and folder scale measurements open. The doc and help checks establish behavior and prerequisites without a benchmark or real-model run.
