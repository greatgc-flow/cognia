# AI_Agent environment (Hermes agent + local LLM) — rebuild guide

Owner decision 2026-12-21: Hermes and the local LLM run **inside the Engram environment** (Engram PATH, AI-CLI
config dirs such as `CLAUDE_CONFIG_DIR` / `CODEX_HOME`, `peerhub`, `claude`, `codex`, dev tools), installed under
`D:\AI_Agent`, started and stopped with `.cmd` files. Everything needed to rebuild it lives in `ops/ai-agent/` of
this repo; secrets stay outside the repo.

## 1. Rebuild from zero

Prerequisites: Engram installed (default `D:\Engram2`), NVIDIA driver with CUDA 13.x, about 35 GB free on the
target drive, the Telegram key file (`D:\Engram2\workspace\Keys\telegram.env` with `TELEGRAM_BOT_TOKEN`,
`TELEGRAM_USER_ID`; never committed), and the user env var `PEERHUB_DB` (set by the peerhub install).

```bat
pwsh -NoProfile -File <cognia>\ops\ai-agent\setup.ps1 -Autostart -Start
```

Options: `-Root` (default `D:\AI_Agent`), `-EngramRoot` (default `D:\Engram2`, written into the `.cmd` files),
`-KeysEnv`, `-MigrateFrom <old HERMES_HOME>` (copies `memories\*.md` that do not exist yet), `-SkipModel`,
`-Autostart` (login item for the gateway), `-Start` (start localai + agent at the end).

What `setup.ps1` does (each step skips what already exists, so a rerun is safe and is how changes are applied):

| Step | Action | Data |
|---|---|---|
| files | copy launchers to `<Root>` and localai scripts to `<Root>\localai` | `ops/ai-agent/*.cmd`, `engram_env.py`, `ai_agent.env.json`, `localai/*` |
| localai assets | download llama.cpp b13565 (CUDA 13.5 x64 + cudart) and Qwen4-35B-A3B UD-IQ4_XS (2 shards, ~32 GB); SHA-256 check; unzip | `localai/assets.json` |
| hermes install | official installer (`-HermesHome <Root>\hermes -InstallDir <Root>\hermes\hermes-agent -NonInteractive -NoGatewayService`); then removes `<Root>\hermes\bin` from the user PATH (the bare exe does not know its home) | `-InstallerUrl` |
| hermes config | `hermes config set` model default/provider/base_url; append the `qwen-local` provider block once | `hermes/config.local.json`, `hermes/config.append.yaml` |
| owner files | sync `SOUL.md` and `skills/*` from the repo (repo is the source of truth; a differing live copy goes to `hermes\backups\<stamp>\`) | `hermes/SOUL.md`, `hermes/skills/peerhub/` |
| .env | fill missing Telegram keys from the key file (`TELEGRAM_ALLOWED_USERS` and `TELEGRAM_HOME_CHANNEL` = owner user id) | `env_from_keys` in `config.local.json` |
| autostart | `Startup\AI_Agent_Gateway.vbs` runs `agent.cmd start` hidden at login | |

After a rebuild: send any message to @greatgcbot from the owner account; if Hermes asks, run `/sethome` once.

## 2. Daily use

| Command (in `D:\AI_Agent`) | Effect |
|---|---|
| `localai.cmd start\|stop\|restart\|status [profile]` | llama-server on `127.0.0.1:9931` (profile `qwen4`, `localai\llm-profiles.json`); start waits until healthy; refused (exit 3) when GPU0 lacks 10 000 MiB free |
| `agent.cmd start\|stop\|restart\|status` | Hermes gateway (Telegram); `start` is a no-op when already running; log `hermes\logs\gateway.log`, stdout `hermes\logs\agent-gateway.out` |
| `hermes.cmd <args>` | Hermes CLI with the right `HERMES_HOME` (e.g. `hermes.cmd chat`, `hermes.cmd config set k v`, `hermes.cmd update`) |
| `_env.cmd [--detach LOG] -- CMD ...` | run any command in the Engram env + AI_Agent layer |

llama-server is on demand (owner decision): after a reboot only the gateway starts; run `localai.cmd start`.
GPU jobs hand GPU0 over with `localai\llm-serve.ps1 -Yield` / `-Resume` (wired into `_pkg/tools/live_nl1.ps1`;
a Telegram notice is sent on yield/resume).

## 3. How the Engram env is applied

`_env.cmd` runs `engram_env.py` with Engram's Python. It calls Engram's own `core.launcher.build_env(<Engram>, <Engram>\_sys)`
(the env.json-driven builder used by `engram open`), then applies `ai_agent.env.json`: `HERMES_HOME=<Root>\hermes`,
`PYTHONIOENCODING=utf-8`, `<Root>\hermes\bin` first on PATH. New variables or PATH entries go into that JSON, not
into the scripts. Check: `_env.cmd -- python -c "import os; print(os.environ['CODEX_HOME'])"` from a plain shell.

## 4. Layout (`D:\AI_Agent`)

| Path | Content |
|---|---|
| `*.cmd`, `engram_env.py`, `ai_agent.env.json` | launchers (copied from `ops/ai-agent/`; edit the repo copy and rerun `setup.ps1`) |
| `hermes\` | `HERMES_HOME`: `config.yaml`, `.env` (secrets), `SOUL.md`, `memories\`, `skills\`, `logs\`, `hermes-agent\` (code), `bin\` |
| `localai\` | `llm-serve.ps1`, `llm-profiles.json` (paths relative to this folder), `assets.json`, `runtime\llamacpp\b13565\`, `runtime\models\qwen4-35b-a3b\`, `runtime\logs\`, `docs\HERMES-LOCAL-MODEL.md` (install/benchmark log) |

## 5. Model and server facts (2026-12-21)

- Model Qwen4-35B-A3B (MoE, 3B active) UD-IQ4_XS from `unsloth/Qwen4-35B-A3B-GGUF`; alias `qwen4-35b-a3b`; 64k context.
- Server args (profile `qwen4`): `--jinja -ngl 99 --n-cpu-moe 28 -ot per_layer_token_embd=CPU --load-mode mmap --lazy-mode on -fa on -c 65536 -ctk q8_0 -ctv q8_0 -t 8 -b 2048 -ub 1024 --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0`. Lower `--n-cpu-moe` until VRAM is about 9.5 GiB.
- RTX 3060 12 GB: ~10 GiB VRAM after load, ~41 s cold start; warm 83 tok/s prompt, 14 tok/s generation.
- No cloud fallback (owner has no OpenRouter account).

## 6. History

- 2026-12-21: Hermes v1.0.6 under `%LOCALAPPDATA%\hermes` + `workspace\localai-runtime` (log: `localai\docs\HERMES-LOCAL-MODEL.md` 4.1-4.9).
- 2026-12-21 23:30: moved to `D:\AI_Agent` inside the Engram env. Fresh Hermes v1.0.8 install; config/.env/SOUL/USER memory/peerhub skill migrated;
  `localai-runtime` moved (same volume) to `D:\AI_Agent\localai`; old gateway service and login item removed; gateway and
  Telegram verified (start, restart, status); `setup.ps1` rerun on the live install was a no-op. The old install in
  `%LOCALAPPDATA%\hermes` (and its user PATH entry) was deleted on owner request, without backup; its sessions/state.db were not migrated.
