# AI_Agent environment (Hermes, OpenClaw, local LLM) — test bed guide

Owner decision 2026-12-22: `AI_Agent` lives in the Engram workspace (`<Engram>\workspace\AI_Agent`) and runs through the
existing `engram open` feature, so every program gets the Engram environment (PATH, `CLAUDE_CONFIG_DIR`, `CODEX_HOME`,
`peerhub`, dev tools). It is a **test bed**; section 5 lists the seams for the later Cognia integration.
Source of all files: `ops/ai-agent/` in this repo. Secrets stay outside the repo and outside `AI_Agent`'s JSON files.

## 1. Build or rebuild

Prerequisites: Engram, an NVIDIA driver with CUDA 13.x, about 45 GB free, Node >= 26.1 (Engram has it).

```bat
set ENGRAM_ROOT=<Engram>
pwsh -NoProfile -File <cognia>\ops\ai-agent\setup.ps1 -Autostart hermes
```

`setup.ps1` copies the kit, then runs `ai.cmd install llm|hermes|openclaw`. Each step skips what exists, so a rerun is
how kit changes are applied. An existing `llm-profiles.json` (the user's model list) and `selection.json` are kept.

## 2. Daily use

| Command | Effect |
|---|---|
| `ai.cmd status [--json]` | what is installed, running, selected and connected |
| `ai.cmd install hermes\|openclaw\|llm` | install or repair one component |
| `hermes.cmd ...`, `openclaw.cmd ...` | the agent's own CLI with its home folder set |
| `ai.cmd connect AGENT telegram\|slack` | asks for missing tokens (hidden input), saves them in `Keys`, configures the agent |
| `ai.cmd gateway AGENT start\|stop\|restart\|status` | chat gateway (`agent.cmd` = the Hermes one) |
| `ai.cmd desktop AGENT` | desktop app; the first use builds (Hermes) or downloads (OpenClaw) it |
| `ai.cmd autostart AGENT...\|off` | start these gateways at Windows login |
| `ai.cmd llm start\|stop\|restart\|status [MODEL]` | llama-server on `127.0.0.1:9931` (`localai.cmd` = same) |
| `ai.cmd model list\|show\|use\|add\|set\|rm\|pull` | manage local models and pick one for both agents |
| `ai.cmd effort [LEVEL] [AGENT]` | show or set the reasoning effort |

Add a model, for example:

```bat
ai.cmd model add small --from qwen4 --hf OWNER/REPO/file.gguf context=65536 "efforts=[]" can_disable=false
ai.cmd model pull small
ai.cmd model use small
```

`add` copies the server flags of the `--from` model; adjust them with `model set` or in `localai/llm-profiles.json`.
From `qwen4`, drop the flags that fit only that model (`--n-cpu-moe`, `-ot per_layer_token_embd=CPU`) and set `min_free_mib`.
Check a new model against "Choosing a model" in section 6 first.
llama-server is on demand (owner decision). GPU jobs take GPU0 with `localai\llm-serve.ps1 -Yield` / `-Resume`
(used by `_pkg/tools/live_nl1.ps1`; a Telegram notice is sent).

Channels: each agent needs **its own bot**; one token cannot serve two gateways, and `connect` refuses it.
Key files: `Keys/telegram.env` (Hermes Telegram bot + owner user id), `Keys/hermes.env` (Hermes Slack),
`Keys/openclaw.env` (OpenClaw Telegram + Slack). `AI_KEYS_DIR` moves the folder.

## 3. How the environment is applied

`ai.cmd` calls `engram open ai.py ...`; Engram runs it with its own Python in its environment, in the script's folder, and
returns the exit code. `ai.py` adds the per-agent variables from `agents.json` (`HERMES_HOME`, `OPENCLAW_*`).
No absolute paths: the Engram root is `ENGRAM_ROOT`, else two levels above the folder.

## 4. Layout

| Path | Content |
|---|---|
| `ai.py`, `*.cmd` | the manager and thin wrappers |
| `agents.json` | registry: agents, install pins, gateways, desktops, channels, key files |
| `selection.json` | current model and effort per agent (user state, not in the kit) |
| `localai\` | `llm-serve.ps1`, `llm-profiles.json` (models), `assets.json` (llama.cpp), `runtime\` |
| `hermes\` | `HERMES_HOME`: config, `.env`, memories, sessions, `hermes-agent\` (code) |
| `hermes-owner\` | `SOUL.md` and `skills\`, copied into `hermes\` by install; a differing live copy goes to `hermes\backups\owner-files\` |
| `openclaw\` | `app\` (pinned npm install), `state\` (config, `.env`), `workspace\`, `desktop\` |

Tests: `python -m pytest ops/ai-agent/test_ai.py` (throwaway copy, no network, no real agents).

## 5. Seams for the Cognia integration

- `ai.cmd status --json` and `ai.cmd model list --json` are the machine-readable views.
- `agents.json` and `llm-profiles.json` are the only sources for agents and models; a Cognia adapter can read them as they are.
- A new agent = one `agents.json` entry; only a new config format needs code (`write_config` / `model_patch` in `ai.py`).
- Every model is a plain OpenAI-compatible endpoint; effort is the standard `reasoning_effort` field.

## 6. Model and server facts (2026-12-21)

- Model Qwen4-35B-A3B (MoE, 3B active) UD-IQ4_XS from `unsloth/Qwen4-35B-A3B-GGUF`; alias `qwen4-35b-a3b`; 64k context.
- Server args (profile `qwen4`): `--jinja -ngl 99 --n-cpu-moe 28 -ot per_layer_token_embd=CPU --load-mode mmap --lazy-mode on -fa on -c 65536 -ctk q8_0 -ctv q8_0 -t 8 -b 2048 -ub 1024 --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0`. Lower `--n-cpu-moe` until VRAM is about 9.5 GiB.
- RTX 3060 12 GB: ~10 GiB VRAM after load, ~41 s cold start; warm 83 tok/s prompt, 14 tok/s generation.
- 2026-12-22 (from `workspace\AI_Agent`): `none`, `low`, `high` and `xhigh` each returned a correct short reply; one
  600-token run gave 8 tok/s in the first 10 s, then 16-18. One-line question end to end: Hermes 111 s, OpenClaw 139 s
  (10-12k prompt tokens). About 13 GB of free RAM is needed; with less, generation drops below 1 tok/s.
- Run `localai.cmd start` unpiped: llama-server inherits the pipe, so a piped start returns only when the server stops.
- No cloud fallback (owner has no OpenRouter account).

### Choosing a model: limits (2026-12-22)

- Context: Hermes refuses a window below 64,000 tokens (`MINIMUM_CONTEXT_LENGTH` in `agent/model_metadata.py`). The model's
  native context must reach that; raising the number in the config does not enlarge what the model can read. Kit value: 65536.
- Tool calls must work through `--jinja` and arrive in `tool_calls`, not as text. Test the languages you use: model cards
  rarely give per-language tool-calling results.
- The architecture must be in the installed llama.cpp build. Names found in b13565: `qwen4exp`, `qwen35`, `qwen35moe`,
  `gemma4`, `lfm2moe`, `granite`. A name in the build is not a load test.
- Memory = weights + KV cache at the full context + compute buffers + host prompt cache. File size alone misleads: a dense
  8B model can need over 5 GiB of KV at 64k, a hybrid or sliding-window model about 0.3-1.1 GiB.
- Host prompt cache: `--cache-ram` defaults to 8192 MiB and the `qwen4` profile does not set it, so RAM can grow with use.
  Setting it lower is untested here; the cost is re-reading long prompts.
- Measured for `qwen4` on 2026-12-22: about 8.5 GiB of VRAM and 7.5 GiB of RAM came back on stop (process private memory
  11.8 GiB). Starting it needs 10,000 MiB of free VRAM.
- While the server is down, agents have no model: expect a connection error (read from the config, not tested).

## 7. History

- 2026-12-21: Hermes v1.0.6 under `%LOCALAPPDATA%\hermes` + `workspace\localai-runtime` (log: `localai\docs\HERMES-LOCAL-MODEL.md` 4.1-4.9).
- 2026-12-21 23:30: moved to `D:\AI_Agent` inside the Engram env. Fresh Hermes v1.0.8 install; config/.env/SOUL/USER memory/peerhub skill migrated;
  `localai-runtime` moved (same volume) to `D:\AI_Agent\localai`; old gateway service and login item removed; gateway and
  Telegram verified (start, restart, status); `setup.ps1` rerun on the live install was a no-op. The old install in
  `%LOCALAPPDATA%\hermes` (and its user PATH entry) was deleted on owner request, without backup; its sessions/state.db were not migrated.
- 2026-12-22: moved to `<Engram>\workspace\AI_Agent`, started through `engram open`; `_env.cmd`, `engram_env.py` and
  `ai_agent.env.json` replaced by `ai.py` + `agents.json`; OpenClaw, Slack, desktop apps, model management and effort added.
  Hermes sessions, memories and Telegram pairing were migrated (every file hash-checked).
- 2026-12-22 (evening): old folder deleted (`D:\AI_Agent`, by the owner, after the lead confirmed that no process used it).
