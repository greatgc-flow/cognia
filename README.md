# Cognia

Local-first AI workbench and knowledge system. Cognia is the product name; CKS (Cognitive Knowledge System) is the historical design and requirement identifier.

Cognia 0.1.0 is a Windows knowledge-base pre-release.

## Release scope

- **Supported on 64-bit Windows with CPython 3.12–3.14.** Install from source with pip. The knowledge base supports folder and single-file ingest of plain UTF-8 files up to 1 MiB each, word search, tracing hits to their sources, removal from search, backup, restore, move and upgrade with a verified backup first. The web interface listens on loopback (`127.0.0.1`), and MCP access is read-only. Web and MCP checks use CPython 3.13 only.
- **Experimental.** Meaning search, the local lab and model download.
- **Unsupported.** Linux and macOS, PDF and Office files, UTF-16 and CP949 input, LAN or public access, the Hermes link and reading a real external knowledge base.

## Quickstart (Windows)

Open the [Cognia 0.1.0 GitHub release](https://github.com/greatgc-flow/cognia/releases/tag/v0.1.0), choose **Source code (zip)** and extract it. Open Command Prompt (cmd) in the extracted folder containing `pyproject.toml`. Install Python 3.13 with the Windows Python launcher if needed. The following creates a virtual environment in the source folder and installs Cognia and its Python dependencies.

```bat
py -3.13 -m venv .venv
".venv\Scripts\python.exe" -m pip install .
call ".venv\Scripts\activate.bat"
```

The release source archive contains Cognia's source, tests, contracts, and documents. It leaves out `ops/`, which holds maintainers' tooling and records and is available in the Git repository at the same tag, where document links into `ops/` resolve.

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

Make a backup before you upgrade Cognia. An older Cognia can refuse to write to data that a newer version has changed, and then reports `This database uses a newer Cognia format.` Install the newer version of Cognia first: that keeps all your data. To keep using the older version, you need a compatible backup made before the upgrade. A backup made after it can contain the newer data, even when the older version made it.

1. Restore the pre-upgrade backup to a new, absent or empty private folder, as shown above. Leave the original knowledge base in place.
2. Set `COGNIA_HOME` to the restored `service` folder and run `cognia kb rebind`.
3. Check reading with a search. Check writing by adding a file to the restored `documents` folder and running `cognia kb ingest --root-id documents`. Sources that you added after the backup are only in the original.

This recovery does not cover the local lab. If the lab reports a newer format, install the newer version of Cognia.

For a direct rename on the same PC, stop Cognia web and MCP processes and close files in the old folder first. The following example renames the entire restored layout. Use an unused name under the same private parent. Run the remaining commands after the rename succeeds.

```bat
ren "%USERPROFILE%\CogniaRestored" "CogniaMoved"
set "COGNIA_HOME=%USERPROFILE%\CogniaMoved\service"
cognia kb rebind --from "%USERPROFILE%\CogniaRestored\service"
cognia kb search watermark
```

The previously configured service path must be gone. Use `--from` for the direct rename. For a verified backup restore, use rebind without `--from`. Update the service selector in any client you restart.

### Optional search by meaning (experimental)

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

## Documents

| Document | Role |
|---|---|
| `docs/design/package/` | Immutable pre-TDD package (Rev.5 design, design review, execution plan Rev.3, audit scripts). Verify with `sha256sum -c SHA256SUMS`. |
| `docs/DECISIONS.md` | Gate and owner-decision register |
| [Session start](AGENTS.md) | Role instructions |
| [Handoff](docs/HANDOFF.md) | Current state and next steps |
| [Lead guide](ops/lead/README.md#restore-and-continue) | Restore the workspace from a clone |
| `docs/design/reuse_inventory.md` | Reuse survey of Engram, LocalAI, ContentFlow, PeerHub |

## License

MIT License. See [LICENSE](LICENSE) for the full text.
