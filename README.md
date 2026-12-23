# Cognia

Local-first AI workbench and knowledge system. Cognia is the product name; CKS (Cognitive Knowledge System) is the historical design and requirement identifier.

- **AI Workbench (Quick Wins):** install Hugging Face models portably, run them on local hardware (llama.cpp GGUF, optional transformers), chat in a localhost WebUI, install datasets, and compare models and quantizations with reproducible evidence.
- **Knowledge system (MVP-A/B/C):** evidence-first capture, semantic compilation, a recursive Wiki, and hybrid retrieval behind one shared CLI/SDK/MCP facade.

Status: in development on `dev`; not released. See `docs/HANDOFF.md` for current state and `docs/DECISIONS.md` for approved scope.

## What works today

- Add UTF-8 text files up to 1 MiB (Korean and English), search them, and trace a hit back to its source.
- Read the same evidence from the command line, the local web page, or an agent (`cognia kb mcp`, read-only).
- Remove an added file from search (`cognia kb remove`), and add it again later. The captured copy stays.
- Not yet: embeddings, PDF/Office files, UTF-16/CP949 text (lines that are not UTF-8 are not searchable).

## Quickstart (Windows)

1. Copy `src\cognia\application\service.example.toml` to `%LOCALAPPDATA%\cognia\service.toml`.
2. Uncomment the `[[evidence]]` block. The steps below use its two example folders, `D:/Cognia/service`
   and `D:/Cognia/documents`; if you choose others, change them here and in the commands (`/` in this file).
3. Create both folders. In the import folder, make the folder `회의 자료` and save a UTF-8 text file
   `notes.txt` in it that has the word `watermark` on one line.
4. Open Command Prompt (`cmd`), not PowerShell. The first line tells Cognia which service folder to use
   (repeat it in each new window); the second creates the marker file `.cognia-root`. `kb ingest` prints
   the values for `<...>`: `job_id`, and `id` and `revision` inside `source_ref`.

```console
set COGNIA_HOME=D:\Cognia\service
echo cognia> D:\Cognia\documents\.cognia-root
cognia kb ingest --root-id documents --relative-path "회의 자료/notes.txt" --idempotency-key first
cognia kb search watermark --mode fts
cognia kb job status <job_id>
cognia kb trace <source_id> --kind source_version --revision <revision>
cognia kb remove --root-id documents --relative-path "회의 자료/notes.txt"
```

Use a new `--idempotency-key` for each new add.

The last command drops `notes.txt` from search. It deletes neither your file nor the captured copy, and a hit you
already have still traces. Run `kb ingest` with a new key to add the file again. A search hit from a file that is
gone from the import folder carries a `SOURCE_FILE_MISSING` warning. A renamed file that you add under its new name
is found under both names, the old one with that warning, until you run `kb remove` with the old path.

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
