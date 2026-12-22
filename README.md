# Cognia

Local-first AI workbench and knowledge system. Cognia is the product name; CKS (Cognitive Knowledge System) is the historical design and requirement identifier.

- **AI Workbench (Quick Wins):** install Hugging Face models portably, run them on local hardware (llama.cpp GGUF, optional transformers), chat in a localhost WebUI, install datasets, and compare models and quantizations with reproducible evidence.
- **Knowledge system (MVP-A/B/C):** evidence-first capture, semantic compilation, a recursive Wiki, and hybrid retrieval behind one shared CLI/SDK/MCP facade.

Status: in development on `dev`; not released. See `docs/HANDOFF.md` for current state and `docs/DECISIONS.md` for approved scope.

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
