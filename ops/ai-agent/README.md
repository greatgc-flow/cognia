# AI_Agent (test bed)

Hermes, OpenClaw and the local LLM, all run inside the Engram environment through `engram open`.
Move the folder anywhere two levels below the Engram root, or set `ENGRAM_ROOT`. Source kit: cognia `ops/ai-agent/`; guide: cognia `docs/AI-AGENT-ENV.md`.

| I want to | Command |
|---|---|
| see everything | `ai.cmd status` |
| chat in the terminal | `hermes.cmd` / `openclaw.cmd tui` |
| open the desktop app | `ai.cmd desktop hermes` / `ai.cmd desktop openclaw` |
| connect a messenger | `ai.cmd connect hermes telegram` (or `slack`; same for `openclaw`) |
| start / stop a gateway | `ai.cmd gateway hermes start` / `stop` / `restart` / `status` |
| start gateways at login | `ai.cmd autostart hermes openclaw` / `ai.cmd autostart off` |
| start / stop the local model | `ai.cmd llm start` / `stop` / `status` |
| list, pick, add, edit, remove models | `ai.cmd model list` / `use` / `add` / `set` / `rm` / `pull` |
| change the reasoning effort | `ai.cmd effort high` (both) or `ai.cmd effort low hermes` |

Settings: `agents.json` (agents, channels, desktops), `localai/llm-profiles.json` (models), `selection.json` (current model and effort).
Tokens: `../Keys/*.env` (override the folder with `AI_KEYS_DIR`); never put them in this folder's JSON files.
