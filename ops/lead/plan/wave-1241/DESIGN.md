# Wave 1241 design

## Exact README replacement

The README lane replaces README.md lines 5–44 with the contents of the fence below. Keep the opening title and paragraph, then the Documents and License sections. The only `console` fence is the existing manual example.

````markdown
Cognia includes a local AI workbench and is in development on `dev`. The Windows quickstart uses its knowledge-base tools to add UTF-8 text files, search them and trace hits back to their sources.

## Quickstart (Windows)

Use Command Prompt (cmd) on your own PC. Start in the Cognia source folder containing `pyproject.toml`. Install Python 3.13 with the Windows Python launcher if needed. Cognia supports Python 3.12 through 3.14. The following creates a virtual environment in the source folder and installs Cognia and its Python dependencies.

```bat
py -3.13 -m venv .venv
".venv\Scripts\python.exe" -m pip install .
call ".venv\Scripts\activate.bat"
```

Setup creates a private `service` folder and a `documents` folder with its import marker. Use a new or empty plain folder under your Windows profile. Keep the knowledge base outside the source folder and use a local folder with private permissions. Setup writes the knowledge base entry to `%LOCALAPPDATA%\cognia\service.toml` unless `COGNIA_SERVICE_CONFIG` selects a different file.

```bat
cognia kb setup "%USERPROFILE%\CogniaKB"
```

Look for `"status": "OK"` and the paths in `data.service_root` and `data.documents`. Set the service path in this cmd window, then create a sample note and add the folder.

```bat
set "COGNIA_HOME=%USERPROFILE%\CogniaKB\service"
echo Check the watermark.>"%USERPROFILE%\CogniaKB\documents\notes.txt"
cognia kb ingest --root-id documents
cognia kb search watermark
```

Look for `notes.txt` marked `added` in `data.files`, `data.counts.added` equal to 1, and a hit in `data.hits` with a source anchor. The default search is `fts` (word search) and returns up to 20 hits. Search hits carry IDs and anchors. The manual example below shows how to use IDs with job status and trace. For help, run `cognia kb --help`. Repeat the virtual environment activation and set `COGNIA_HOME` to the current service folder in each new cmd window. If this Windows account already uses a different Cognia knowledge base, switching requires an explicit `kb rebind` for the new service folder.

Put your own files in `documents` or its subfolders, then repeat folder ingest. It reads nonempty plain UTF-8 files up to 1 MiB, including Korean and English text. PDF, Office, UTF-16 and CP949 are outside this workflow. The walk skips hidden entries, links and junctions, hard-linked files, unsafe names and non-plain entries. Repeat the same command after editing a file. Expect `updated` for an indexed edit and `unchanged` for an identical published file. A deleted source file can be reported as `missing` while the captured text remains searchable. `kb remove` drops an add from search and keeps the captured history. Review `failed` and `not_run` rows even when the envelope says `OK`. The exit code is 1 if either count is nonzero. If Cognia says the PC is busy, run the same command again. During a writer or storage error, follow the printed advice before retrying.

### Local web page and read-only MCP

With the same environment and service folder selected, start the local web page.

```bat
cognia serve
```

Expect `Cognia WebUI: http://127.0.0.1:8765/`. Open the Knowledge link and search for `watermark`. The server listens on this PC only. If the port is in use, choose a free port with `--port`. Press Ctrl+C in cmd to stop the server before switching folders or updating the program.

For a local MCP client that accepts an `mcpServers` entry, use the installed executable and the full service path. Replace both example paths with yours. The client starts a stdio process and can list the read-only search, read, trace, context and capability tools. Use the `service` folder of the knowledge base you want the client to read.

```json
{
  "mcpServers": {
    "cognia": {
      "command": "C:\\src\\cognia\\.venv\\Scripts\\cognia.exe",
      "args": ["--data-root", "C:\\Users\\YourName\\CogniaKB\\service", "kb", "mcp"]
    }
  }
}
```

### Backup and restore

Keep the backup outside the knowledge base in a separate, absent or empty folder on a writable local drive. The backup includes your documents and every captured version still in history, including removed versions. The backup is unencrypted. Anyone who can read the backup folder can read those contents. Keep access private and leave the manifest and files together. Local lab job history, model/runtime files and host configuration outside the knowledge roots belong to the original installation.

```bat
cognia kb backup "%USERPROFILE%\CogniaBackup"
```

A successful backup returns `"status": "OK"` with `data.backup`, `data.files`, `data.bytes` and `data.contains`. The backup folder contains `cognia-backup.json`.

Restore to a different absent or empty **private** folder. Verify that restore succeeds before setting the new service path or running rebind. Keep the old files and the backup until you have checked the restored results. Restore verifies the backup files against the manifest and reports `data.service_root`, `data.import_roots` and `data.next`. If it reports damage, use a known good backup. Restore creates the copy. The explicit rebind is the step that switches this account’s knowledge-base binding.

```bat
cognia kb restore "%USERPROFILE%\CogniaBackup" "%USERPROFILE%\CogniaRestored"
```

```bat
set "COGNIA_HOME=%USERPROFILE%\CogniaRestored\service"
cognia kb rebind
cognia kb search watermark
```

After rebind, expect `"status": "OK"`, the restored `data.service_root`, and a search hit again. Once switched, a write to the previously bound copy can give `CONFLICT` and rebind advice. Use the restored `documents` folder for subsequent adds.

For a direct rename on the same PC, stop Cognia web and MCP processes and close files in the old folder first. The following example renames the entire restored layout. Use an unused name under the same private parent. Run the remaining commands after the rename succeeds.

```bat
ren "%USERPROFILE%\CogniaRestored" "CogniaMoved"
set "COGNIA_HOME=%USERPROFILE%\CogniaMoved\service"
cognia kb rebind --from "%USERPROFILE%\CogniaRestored\service"
cognia kb search watermark
```

The previously configured service path must be gone. Use `--from` for the direct rename. For a verified backup restore, use rebind without `--from`. Update the service selector in any client you restart.

### Optional search by meaning

Word search is available from setup. Meaning mode requires `semantic_profile = "e5-small"` in the selected `[[evidence]]` entry and the optional Transformers runtime and verified pinned model for that service. An owner can run the following after those prerequisites are in place.

```bat
cognia kb embed
cognia kb search watermark --mode meaning
```

Embed reports `embedded`, `skipped`, `failed` and `remaining` under `data`. Meaning mode combines word search with matches from local vectors when available. It can return word-only results with warnings if the model or vectors are unavailable. Without semantic configuration, meaning mode and embed report `UNSUPPORTED_CAPABILITY`. Word search remains available.

### Updating Cognia

Make a verified backup and stop Cognia web and MCP processes. From the newer source folder with the existing Cognia virtual environment active, update the installed program.

```bat
python -m pip install --upgrade .
```

Keep your `service.toml` and the knowledge folders outside the program folder. Select your current service folder again and run the same search to check the update.

## Manual setup and single-file commands

The following alternative example uses the source template and illustrates a single-file capture. Use private folders under your control and a Windows account whose local namespace is available for this example.

1. Copy `src\cognia\application\service.example.toml` to `%LOCALAPPDATA%\cognia\service.toml` for a fresh manual setup.
2. Uncomment the `[[evidence]]` block. The steps below use its two example folders, `D:/Cognia/service`
   and `D:/Cognia/documents`. If you choose others, change them here and in the commands (`/` in this file).
3. Create both folders. In the import folder, make the folder `회의 자료` and save a UTF-8 text file
   `notes.txt` in it that has the word `watermark` on one line.
4. Open Command Prompt with the Cognia virtual environment active. The first line tells Cognia which service folder to use
   (repeat it in each new window). The second creates the marker file `.cognia-root`. `kb ingest` prints
   the values for the placeholders. Use `data.job_id` and the `id` and `revision` in `data.source_ref`.
   Substitute the values, including removing each pair of angle brackets, before running those lines.

```console
set COGNIA_HOME=D:\Cognia\service
echo cognia> D:\Cognia\documents\.cognia-root
cognia kb ingest --root-id documents --relative-path "회의 자료/notes.txt" --idempotency-key first
cognia kb search watermark --mode fts
cognia kb job status <job_id>
cognia kb trace <source_id> --kind source_version --revision <revision>
cognia kb remove --root-id documents --relative-path "회의 자료/notes.txt"
```

Use a new `--idempotency-key` for each new add. Reuse a key only to retry the same add. After the source is searchable, job status reports `data.state` as `SUCCEEDED` and trace returns `data.root` with the source ref. The last command drops `notes.txt` from search and keeps your file and the captured copy. A hit you already have still traces. Run single-file ingest with a new key to add the file again. A hit from an import file that is gone carries a `SOURCE_FILE_MISSING` warning. A renamed file you add under its new name can appear under both names until you remove the old path.

````

### Command and output evidence

Paths in the table are relative to `product/`. The install, environment, file creation and rename commands are Windows/Python operations. The package and CLI dependencies they use are cited with each group.

| README command | Evidence |
|---|---|
| `py -3.13 -m venv .venv`, `".venv\Scripts\python.exe" -m pip install .`, `call ".venv\Scripts\activate.bat"`, `python -m pip install --upgrade .` | `pyproject.toml:1–16,21–22,31–39` defines the supported Python range, dependencies, wheel and console entry point. |
| `cognia kb setup` | `src/cognia/cli/product.py:29,174–184,200–204` and `src/cognia/application/kb_setup.py:183–226,230–266` prove layout, marker, default identity and result. `src/cognia/application/policy_config.py:77–83` proves config selection. |
| All `set` forms, `--data-root` and both `echo` forms | `src/cognia/cli/main.py:180–183` consumes the selector. `src/cognia/application/kb_setup.py:198–215,259–263` proves the marker and note placement. `tests/kb_user/test_quickstart.py:23–41` checks the manual marker and example paths. The new ASCII echo note is also valid UTF-8. |
| Folder and single-file `kb ingest` | `src/cognia/cli/evidence.py:20–21,37–44,336–389,412–440,512–519`, `src/cognia/application/kb_folder.py:34,73–89,179–207,217–284` and `src/cognia/application/evidence.py:574–644`. The deadline is 120 seconds per interactive capture. |
| All `kb search` examples and the `--mode`/`--top-k` options | `src/cognia/cli/evidence.py:58–63,95–100` and `src/cognia/application/evidence.py:661–710,721–759,796–890` prove default FTS, exact unit-ID matching, hybrid mode, hit anchors and missing-file/fallback warnings. |
| `cognia kb --help` | `src/cognia/cli/main.py:159–170,180–183,224–236` creates and invokes the argparse help route. L6 adds the equivalent bare `help` command. |
| `cognia serve` and `--port` | `src/cognia/cli/main.py:93–121,197–201`, `src/cognia/web/server.py:12–17,29–48` and `src/cognia/web/app.py:229–236,263–264` prove service selection, default port, localhost URL and Knowledge link. |
| MCP executable/args | `pyproject.toml:21–22` and `src/cognia/cli/main.py:180–183` for executable and global option placement. `src/cognia/cli/evidence.py:85–87,444–472` and `src/cognia/mcp/stdio.py:38,199–204` prove stdio and the tool list. The outer JSON object is a client convention. |
| `kb backup` | `src/cognia/cli/product.py:55,146–171,185–187` and `src/cognia/application/kb_backup.py:35–51,123–129,149–174,406–434` prove the signature, inventory, output fields and history disclosure. |
| `kb restore` | `src/cognia/cli/product.py:56–58,156–157` and `src/cognia/application/kb_backup.py:477–551` prove byte verification, private destination and output fields. |
| `kb rebind`, `ren` and `kb rebind --from` | `src/cognia/cli/product.py:59–60,158–159`, `src/cognia/application/kb_backup.py:554–562,581–624` and `src/cognia/application/facade.py:33–34,228–231` prove selector transfer, direct-rename constraints and stale-write advice. |
| `kb embed` | `src/cognia/cli/evidence.py:34–35,273–297,516–519`, `src/cognia/application/evidence.py:346–365,371–398`, `src/cognia/application/evidence_config.py:148–160` and `src/cognia/application/semantic_model.py:81–108` prove the optional config, pinned model and report. `pyproject.toml:18–19` supplies the optional runtime. |
| `kb job status`, `kb trace` and `kb remove` | `src/cognia/cli/evidence.py:46–56,65–71,300–333` and `src/cognia/application/evidence.py:465–513,892–904,1030–1097` prove the syntax, retained capture and result shapes. |

## HONEST help design

Use the existing registration point at `src/cognia/cli/evidence.py:24–87` and collaborate with `product.register`, which runs during the call to `parser.add_subparsers`. Add `evidence.add_kb_verb(group, name, *, summary=None, **kwargs)`. When a summary is supplied, pass it to argparse as `help` and set `_kb_public=True` on the returned parser. For compatibility-only choices call argparse without a `help` keyword and omit the marker. Return the child parser so existing argument and operation defaults stay in place. Use the helper for top-level product and evidence verbs. Nested parsers keep their current construction. At the end of `evidence.register`, set `commands.metavar` to braces around the comma-joined names from `commands.choices.items()` whose parser has `get_default("_kb_public") is True`, in registration order. The metavar controls usage and the group label, and the same registration supplies argparse’s help rows. The product keeps one registration per command and one source of visibility. Preserve all parser choices, existing child help and argparse’s product error mapping. Omit the `help` keyword for hidden verbs, since argparse can display a row even for `help=SUPPRESS`.

Register `help` as a public evidence verb with `operation="help"` and a `kb_help_parser` default referring to the parent `kb` parser. In `evidence.run` handle it before the MCP check and before request ID generation. Call `args.kb_help_parser.print_help()` and return 0. Stdout is the same argparse text as `kb --help`, which retains its normal `SystemExit(0)` behavior. Neither form opens evidence or reads config. No `main.py` edit. Direct invocation of a compatibility route and argparse invalid-choice diagnostics keep existing behavior.

Use these exact row summaries in parser registration order.

| Verb | Summary |
|---|---|
| setup | set up a private knowledge base |
| backup | back up the selected knowledge base |
| restore | verify and restore a knowledge base |
| rebind | select a restored or moved knowledge base (use --from for a direct rename) |
| doctor | check the selected knowledge base |
| reindex | re-capture sources indexed before Korean matching |
| embed | prepare search by meaning (requires optional configuration and a pinned model) |
| ingest | add a folder with --root-id, or one file with both single-file options |
| remove | drop one added file from search; the captured copy stays |
| job | check a capture job with job status JOB_ID |
| search | search by words (default), exact unit ID or meaning (optional model configuration) |
| trace | trace a captured source or span with --kind source_version or --kind span |
| read | read a captured span |
| context | collect passages for a word query |
| capabilities | show the selected knowledge base's capabilities |
| mcp | serve the read-only evidence tools over stdio |
| help | show the available knowledge-base commands |

Hide `init`, `compile`, `proposal`, `approve`, `wiki`, `correct` and `audit` from both the rows and the visible metavar. ANALYSIS records all current states. `embed` stays visible with its prerequisite and `reindex` remains useful for legacy sources. Help is static across homes. Use configuration-independent command registration and a qualified semantic fixture for the advertised optional command.
