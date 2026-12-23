# Cognia

Local-first AI workbench and knowledge system. Cognia is the product name; CKS (Cognitive Knowledge System) is the historical design and requirement identifier.

- **AI Workbench (Quick Wins):** install Hugging Face models portably, run them on local hardware (llama.cpp GGUF, optional transformers), chat in a localhost WebUI, install datasets, and compare models and quantizations with reproducible evidence.
- **Knowledge system (MVP-A/B/C):** evidence-first capture, semantic compilation, a recursive Wiki, and hybrid retrieval behind one shared CLI/SDK/MCP facade.

Status: in development on `dev`; not released. See `docs/HANDOFF.md` for current state and `docs/DECISIONS.md` for approved scope.

## What works today

- Add UTF-8 text files up to 1 MiB (Korean and English), search them, and trace a hit back to its source.
- Read the same evidence from the command line, the local web page, or an agent (`cognia kb mcp`, read-only).
- Not yet: embeddings, PDF/Office files, UTF-16/CP949 text (lines that are not UTF-8 are not searchable).

## Quickstart (Windows)

1. Copy `src\cognia\application\service.example.toml` to `%LOCALAPPDATA%\cognia\service.toml`.
2. Uncomment the `[[evidence]]` block and change only the two folders: `service_root` must equal
   `--data-root` (default `%USERPROFILE%\.cognia`, or `COGNIA_HOME`); use `/` in paths.
3. Create both folders. In the import folder, make the folder `회의 자료` and save a UTF-8 text file
   `notes.txt` in it that has the word `watermark` on one line.
4. Open Command Prompt (`cmd`), not PowerShell. The first line below creates the marker file
   `.cognia-root`; replace each `<...>` with the value printed by an earlier command.

```console
echo cognia> D:\Cognia\documents\.cognia-root
cognia kb ingest --root-id documents --relative-path "회의 자료/notes.txt" --idempotency-key first
cognia kb search watermark --mode fts
cognia kb job status <job_id>
cognia kb trace <source_id> --kind source_version --revision <revision>
```

Use a new `--idempotency-key` for each new add.

## Documents

| Document | Role |
|---|---|
| `docs/design/package/` | Immutable pre-TDD package (Rev.5 design, G0 review, execution plan Rev.3, audit scripts). Verify with `sha256sum -c SHA256SUMS`. |
| `docs/DECISIONS.md` | Gate and owner-decision register |
| `docs/HANDOFF.md` | Current state, lanes, resume line |
| `docs/design/reuse_inventory.md` | Reuse survey of Engram, LocalAI, ContentFlow, PeerHub |
| `AGENTS.md` | Rules for implementers and reviewers |

## License

Not yet chosen (owner decision).
