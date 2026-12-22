"""ai.py - one entry point for the AI_Agent test bed (Hermes, OpenClaw, local LLM).

Started by the .cmd files through `engram open ai.py ...`, so it already runs inside the Engram environment.
Everything it manages is described in agents.json (agents, channels, desktops) and localai/llm-profiles.json (models).

  ai status [--json]                         what is installed, running and selected
  ai install hermes|openclaw|llm             install or repair one component (skips what is already there)
  ai run AGENT [ARGS...]                     the agent's own CLI (hermes.cmd / openclaw.cmd do this)
  ai gateway AGENT start|stop|restart|status chat gateway (Telegram/Slack)
  ai connect AGENT telegram|slack            ask for missing tokens, save them in Keys, configure the agent
  ai desktop AGENT                           launch the desktop app (first use installs/builds it)
  ai autostart AGENT... | off                start these gateways at Windows login
  ai llm start|stop|restart|status [MODEL]   local llama-server
  ai model list|show|use|add|set|rm|pull     manage local models (`ai model` for details)
  ai effort [LEVEL] [AGENT]                  show or set the reasoning effort (off/low/high/...)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REG_FILE, SEL_FILE = ROOT / "agents.json", ROOT / "selection.json"
DETACHED = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
MODEL_HELP = """ai model list [--json]
ai model show NAME
ai model use NAME                            select it for both agents (switches a running server)
ai model add NAME --from MODEL [--file GGUF | --hf REPO/PATH.gguf ...] [KEY=VALUE ...]
ai model set NAME KEY=VALUE [KEY=VALUE ...]  e.g. context=32768 efforts=["low","high"] min_free_mib=8000
ai model rm NAME [--files]                   --files also deletes its folder under runtime/models
ai model pull NAME                           download missing files (sha256 checked)"""


def die(msg: str, code: int = 1):
    print(f"[ai] {msg}", file=sys.stderr)
    sys.exit(code)


def engram_root() -> Path:
    base = os.environ.get("BASE_DIR") or os.environ.get("ENGRAM_ROOT")
    return Path(base) if base else ROOT.parent.parent


VARS = {
    "root": ROOT.as_posix(),
    "workspace": ROOT.parent.as_posix(),
    "engram": engram_root().as_posix(),
    "keys": Path(os.environ.get("AI_KEYS_DIR") or ROOT.parent / "Keys").as_posix(),
}


def expand(v):
    """Replace {root}/{workspace}/{engram}/{keys} in every string of a JSON value."""
    if isinstance(v, str):
        for k, val in VARS.items():
            v = v.replace("{" + k + "}", val)
        return v
    if isinstance(v, list):
        return [expand(x) for x in v]
    if isinstance(v, dict):
        return {k: expand(x) for k, x in v.items()}
    return v


def read_json(p: Path, default=None):
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_text(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def write_json(p: Path, obj):
    write_text(p, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


REG = expand(read_json(REG_FILE))
AGENTS = REG["agents"]
PROFILES = Path(REG["llm"]["profiles"])


def has_console() -> bool:
    """isatty() is also true for NUL on Windows, so ask the console itself; a prompt without one would wait forever."""
    import ctypes
    import msvcrt
    try:
        return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(msvcrt.get_osfhandle(0)), ctypes.byref(ctypes.c_ulong())))
    except OSError:
        return False


# ---------- key files ----------

def read_env(p: Path) -> dict:
    if not p.exists():
        return {}
    pairs = (ln.split("=", 1) for ln in p.read_text(encoding="utf-8-sig").splitlines() if re.match(r"^[A-Z0-9_]+=", ln))
    return {k: v.strip() for k, v in pairs}


def write_env(p: Path, values: dict):
    """Set KEY=VALUE lines in place and keep every other line."""
    lines = p.read_text(encoding="utf-8-sig").splitlines() if p.exists() else []
    lines = [ln for ln in lines if ln.split("=", 1)[0] not in values]
    write_text(p, "\n".join(lines + [f"{k}={v}" for k, v in values.items()]) + "\n")


# ---------- selection and models ----------

def models() -> dict:
    return {k: v for k, v in read_json(PROFILES, {}).items() if not k.startswith("_")}


def save_models(changed: dict):
    raw = read_json(PROFILES, {})
    write_json(PROFILES, {**{k: v for k, v in raw.items() if k.startswith("_")}, **changed})


def selection() -> dict:
    sel = read_json(SEL_FILE, {})
    d = REG["defaults"]
    return {"model": sel.get("model", d["model"]), "effort": {a: sel.get("effort", {}).get(a, d["effort"]) for a in AGENTS}}


def get_model(name: str) -> dict:
    m = models().get(name)
    if not m:
        die(f"unknown model '{name}'; known: {', '.join(models())}")
    return m


def levels(m: dict) -> list[str]:
    return (["off"] if m.get("can_disable") else []) + list(m.get("efforts", []))


# ---------- running things ----------

def agent(name: str) -> dict:
    if name not in AGENTS:
        die(f"unknown agent '{name}'; known: {', '.join(AGENTS)}")
    return AGENTS[name]


def agent_env(a: dict) -> dict:
    env = {**os.environ, **REG["env"], **a["env"]}
    env["PATH"] = ";".join([*(str(Path(p)) for p in a.get("path_prepend", [])), env["PATH"]])
    return env


def installed(a: dict) -> bool:
    return Path(a["cli"][-1]).exists()


def cli(name: str, args: list[str], *, capture=False, stdin: str | None = None) -> subprocess.CompletedProcess:
    a = agent(name)
    if not installed(a):
        die(f"{name} is not installed; run: ai install {name}")
    return subprocess.run([*a["cli"], *args], env=agent_env(a), cwd=ROOT, input=stdin, encoding="utf-8", errors="replace",
                          stdout=subprocess.PIPE if capture else None, stderr=subprocess.STDOUT if capture else None)


def cli_ok(name: str, args: list[str], stdin: str | None = None):
    r = cli(name, args, capture=True, stdin=stdin)
    if r.returncode:
        die(f"{name} {' '.join(args[:3])} failed:\n{(r.stdout or '')[-1500:]}")


def detach(argv: list[str], env: dict, log: str, cwd: Path = ROOT) -> int:
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    with open(log, "ab") as f:
        p = subprocess.Popen(argv, env=env, cwd=cwd, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             creationflags=DETACHED, close_fds=True)
    print(f"STARTED pid={p.pid} log={log}")
    return p.pid


def runs(pid: str, program: str) -> bool:
    """True when the process command line names program: Windows reuses PIDs, so a PID file alone proves nothing."""
    r = subprocess.run(["pwsh", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"],
                       capture_output=True, encoding="utf-8", errors="replace")
    norm = lambda s: s.replace("\\", "/").lower()
    return norm(program) in norm(r.stdout or "")


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


# ---------- gateway ----------

def gateway_up(name: str) -> bool:
    a = agent(name)
    g = a["gateway"]
    if not installed(a):
        return False
    if "port" in g:
        return port_open(g["port"])
    return g["running_text"] in (cli(name, g["status"], capture=True).stdout or "")


def gateway(name: str, act: str) -> int:
    a = agent(name)
    g = a["gateway"]
    if act == "status":
        if "status" in g:
            return cli(name, g["status"]).returncode
        up = gateway_up(name)
        print(f"{'UP' if up else 'DOWN'} {name} gateway port={g['port']}")
        return 0 if up else 1
    if act in ("stop", "restart"):
        if "stop" in g:
            cli(name, g["stop"])
        else:
            pid_file = Path(g["pid_file"])
            if gateway_up(name) and pid_file.exists():
                pid = pid_file.read_text().strip()
                if not runs(pid, a["cli"][-1]):
                    die(f"{name} gateway is up, but pid {pid} is not it; stop it where it was started")
                if subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], stdout=subprocess.DEVNULL).returncode:
                    die(f"could not stop {name} gateway pid {pid}")
                print(f"STOPPED {name} gateway pid={pid}")
            pid_file.unlink(missing_ok=True)
        if act == "stop":
            return 0
    if gateway_up(name):
        print(f"ALREADY_RUNNING {name}")
        return 0
    if not installed(a):
        die(f"{name} is not installed; run: ai install {name}")
    pid = detach([*a["cli"], *g["run"]], agent_env(a), g["log"])
    if "pid_file" in g:
        write_text(Path(g["pid_file"]), str(pid))
    return 0


# ---------- agent configuration (one writer per config dialect) ----------

def flatten(d: dict, prefix=""):
    for k, v in d.items():
        if isinstance(v, dict) and k != "models":  # the model table is written whole, so removed models disappear
            yield from flatten(v, f"{prefix}{k}.")
        else:
            yield prefix + k, v


def write_config(name: str, patch: dict) -> bool:
    """Returns False when the agent already had every value."""
    a = agent(name)
    if a["dialect"] == "hermes":
        # Each `config set` starts the whole CLI, so skip what we wrote before, as long as nobody changed the file since.
        cfg, memo = Path(a["config_file"]), Path(a["config_file"] + ".applied.json")
        digest = lambda: hashlib.sha256(cfg.read_bytes()).hexdigest()
        last = read_json(memo, {})
        done = last["values"] if last and cfg.exists() and last["sha256"] == digest() else {}
        todo = {k: v for k, v in flatten(patch) if k not in done or done[k] != v}
        for k, v in todo.items():
            cli_ok(name, ["config", "set", k, v if isinstance(v, str) else json.dumps(v)])
        write_json(memo, {"sha256": digest(), "values": {**done, **todo}})
        return bool(todo)
    else:
        cli_ok(name, ["config", "patch", "--stdin"], stdin=json.dumps(patch))
        return True


def model_patch(name: str, all_models: dict, sel: dict) -> dict:
    """The selected model, every known model and the effort, in the agent's own config shape."""
    a, cur = agent(name), all_models[sel["model"]]
    pid, base = a["provider_id"], f"http://127.0.0.1:{cur['port']}/v1"
    effort = sel["effort"][name]
    if a["dialect"] == "hermes":
        return {
            "model": {"default": cur["alias"], "provider": pid, "base_url": base},
            "providers": {pid: {"base_url": base, "models": {
                m["alias"]: {"reasoning_efforts": m.get("efforts", []), "context_window": m["context"]} for m in all_models.values()}}},
            "agent": {"reasoning_effort": "none" if effort == "off" else effort},
        }
    entries = [{
        "id": m["alias"], "name": m["alias"], "input": ["text"], "reasoning": bool(m.get("efforts")),
        "contextWindow": m["context"], "maxTokens": m.get("max_tokens", 8192),
        "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        "compat": {"toolSchemaProfile": "llamacpp", "supportsReasoningEffort": bool(m.get("efforts")),
                   **({"supportedReasoningEfforts": m["efforts"]} if m.get("efforts") else {}),
                   **({"reasoningEffortMap": {"off": "none"}} if m.get("can_disable") else {})},
    } for m in all_models.values()]
    return {
        "models": {"mode": "merge", "providers": {pid: {"baseUrl": base, "apiKey": "local", "api": "openai-completions", "models": entries}}},
        "agents": {"defaults": {"model": {"primary": f"{pid}/{cur['alias']}"}, "thinkingDefault": effort,
                                "workspace": a["env"]["OPENCLAW_WORKSPACE_DIR"]}},
    }


def apply_selection(sel: dict, only: str | None = None):
    """Save the selection, then write it to every installed agent."""
    m = get_model(sel["model"])
    for name in AGENTS:
        if sel["effort"][name] not in levels(m):
            fallback = levels(m)[0] if levels(m) else "off"
            print(f"NOTE {name}: '{m['alias']}' has no effort '{sel['effort'][name]}', using '{fallback}'")
            sel["effort"][name] = fallback
    write_json(SEL_FILE, sel)
    for name, a in AGENTS.items():
        if installed(a) and only in (None, name):
            changed = write_config(name, model_patch(name, models(), sel))
            print(f"APPLIED {name}: model={m['alias']} effort={sel['effort'][name]}")
            if changed and a["dialect"] == "hermes" and gateway_up(name):
                gateway(name, "restart")  # OpenClaw reloads its config by itself


# ---------- downloads ----------

def fetch(url: str, dest: Path, sha256: str):
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    if subprocess.call(["curl.exe", "-SfL", "--progress-bar", "-C", "-", "--retry", "5", "-o", str(part), url]):
        die(f"download failed: {url}")
    with open(part, "rb") as f:
        got = hashlib.file_digest(f, "sha256").hexdigest()
    if got != sha256.lower():
        part.unlink()
        die(f"SHA256 mismatch for {dest.name}: got {got}")
    os.replace(part, dest)
    print(f"SHA_OK {dest.name}")


def fetch_asset(x: dict, base: Path):
    if x.get("creates") and (base / x["creates"]).exists():
        return
    dest = base / x["dest"]
    fetch(x["url"], dest, x["sha256"])
    if x.get("unzip_to"):
        out = base / x["unzip_to"]
        out.mkdir(parents=True, exist_ok=True)
        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32" / "tar.exe"), "-xf", str(dest), "-C", str(out)], check=True)


def hf_source(spec: str, name: str) -> dict:
    """REPO_OWNER/REPO/path/file.gguf -> download record; Hugging Face publishes the file's sha256 as its LFS id."""
    owner, repo, path = spec.split("/", 2)
    folder, _, file = path.rpartition("/")
    api = f"https://huggingface.co/api/models/{owner}/{repo}/tree/main/{folder}"
    with urllib.request.urlopen(api, timeout=30) as r:
        entry = next((e for e in json.load(r) if e["path"] == path), None)
    if not entry or "lfs" not in entry:
        die(f"not found on Hugging Face: {spec}")
    return {"url": f"https://huggingface.co/{owner}/{repo}/resolve/main/{path}", "dest": f"runtime/models/{name}/{file}",
            "sha256": entry["lfs"]["oid"]}


# ---------- commands ----------

def cmd_model(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(MODEL_HELP)
        return 0
    act, rest = argv[0], argv[1:]
    all_m, base, sel = models(), Path(REG["llm"]["assets_base"]), selection()
    if act == "list":
        rows = [{"name": n, "selected": n == sel["model"], "alias": m["alias"], "context": m["context"], "efforts": levels(m),
                 "min_free_mib": m["min_free_mib"], "downloaded": (base / m["model"]).exists()} for n, m in all_m.items()]
        if "--json" in rest:
            print(json.dumps(rows))
        else:
            for r in rows:
                print(f"{'*' if r['selected'] else ' '} {r['name']:<14} {r['alias']:<24} ctx={r['context']:<7} effort={'/'.join(r['efforts']) or '-'}"
                      f"  gpu>={r['min_free_mib']}MiB  {'ready' if r['downloaded'] else 'NOT DOWNLOADED (ai model pull ' + r['name'] + ')'}")
        return 0
    if not rest:
        die("model name missing\n" + MODEL_HELP, 2)
    name, rest = rest[0], rest[1:]
    if act == "add":
        ap = argparse.ArgumentParser(prog="ai model add")
        ap.add_argument("--from", dest="src", required=True, help="model whose server settings to copy")
        ap.add_argument("--file", help="a GGUF already on disk")
        ap.add_argument("--hf", nargs="+", default=[], help="OWNER/REPO/path/file.gguf (all shards, first one first)")
        ap.add_argument("pairs", nargs="*")
        o, extra = ap.parse_known_args(rest)
        if name in all_m or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
            die(f"'{name}' already exists or is not a simple lowercase name")
        if bool(o.file) == bool(o.hf):
            die("give exactly one of --file or --hf")
        m = {**get_model(o.src), "alias": name}
        m.pop("sources", None)
        if o.hf:
            m["sources"] = [hf_source(s, name) for s in o.hf]
            m["model"] = m["sources"][0]["dest"]
        else:
            m["model"] = str(Path(os.environ.get("ENGRAM_CALLER_CWD", ".")) / o.file)
        all_m[name] = m
        set_pairs(m, o.pairs + extra)
        save_models(all_m)
        print(f"ADDED {name}; next: {'ai model pull ' + name + ' && ' if o.hf else ''}ai model use {name}")
        return 0
    m = get_model(name)
    if act == "show":
        print(json.dumps(m, indent=2, ensure_ascii=False))
    elif act == "set":
        set_pairs(m, rest)
        all_m[name] = m
        save_models(all_m)
        print(f"UPDATED {name}")
        apply_selection(sel)
        print("Server settings take effect at the next `ai llm restart`.")
    elif act == "use":
        if not (base / m["model"]).exists():
            die(f"{name} is not downloaded; run: ai model pull {name}")
        was_up = llm(["-Status", "-Profile", sel["model"]], quiet=True) == 0
        if was_up and name != sel["model"]:
            llm(["-Stop", "-Profile", sel["model"]])
        old, sel["model"] = sel["model"], name
        apply_selection(sel)
        if was_up and name != old:
            return llm(["-Profile", name])
    elif act == "rm":
        if name == sel["model"]:
            die(f"{name} is selected; `ai model use` another one first")
        del all_m[name]
        save_models(all_m)
        folder = (base / m["model"]).resolve().parent
        if "--files" in rest:
            if Path(REG["llm"]["models_dir"]).resolve() in folder.parents and not any((base / x["model"]).resolve().is_relative_to(folder) for x in all_m.values()):
                shutil.rmtree(folder, ignore_errors=True)
                print(f"DELETED {folder}")
            else:
                print(f"KEPT {folder} (outside runtime/models or used by another model)")
        print(f"REMOVED {name}")
        apply_selection(sel)
    elif act == "pull":
        for s in m.get("sources", []):
            fetch(s["url"], base / s["dest"], s["sha256"])
        print(f"{'READY' if (base / m['model']).exists() else 'MISSING'} {name}")
    else:
        die(MODEL_HELP, 2)
    return 0


def set_pairs(m: dict, pairs: list[str]):
    for p in pairs:
        k, sep, v = p.partition("=")
        if not sep:
            die(f"expected KEY=VALUE, got '{p}'")
        try:
            m[k] = json.loads(v)
        except json.JSONDecodeError:
            m[k] = v
        if k == "context":  # the server's -c flag follows the declared context
            args = m["args"]
            m["args"] = [str(m[k]) if i and args[i - 1] == "-c" else x for i, x in enumerate(args)]


def llm(args: list[str], quiet=False) -> int:
    return subprocess.call([*REG["llm"]["serve"], *args], cwd=ROOT, stdout=subprocess.DEVNULL if quiet else None)


def cmd_llm(argv: list[str]) -> int:
    act = argv[0] if argv else "start"
    prof = ["-Profile", argv[1] if len(argv) > 1 else selection()["model"]]
    flags = {"start": [[]], "stop": [["-Stop"]], "restart": [["-Stop"], []], "status": [["-Status"]], "yield": [["-Yield"]], "resume": [["-Resume"]]}
    if act not in flags:
        die("usage: ai llm start|stop|restart|status|yield|resume [MODEL]", 2)
    rc = 0
    for f in flags[act]:
        rc = llm([*prof, *f])
    return rc


def cmd_effort(argv: list[str]) -> int:
    sel = selection()
    m = get_model(sel["model"])
    if not argv:
        print(f"model {sel['model']}: levels {'/'.join(levels(m)) or 'none'}")
        for a, e in sel["effort"].items():
            print(f"  {a:<9} {e}")
        return 0
    level, only = argv[0], argv[1] if len(argv) > 1 else None
    if level not in levels(m):
        die(f"'{level}' is not supported by {sel['model']}; choose {'/'.join(levels(m))}")
    for name in ([only] if only else AGENTS):
        agent(name)
        sel["effort"][name] = level
    apply_selection(sel, only)
    return 0


def cmd_connect(argv: list[str]) -> int:
    if len(argv) != 2:
        die("usage: ai connect AGENT telegram|slack", 2)
    name, ch_name = argv
    a = agent(name)
    ch = a["channels"].get(ch_name) or die(f"{name} has no channel '{ch_name}'; known: {', '.join(a['channels'])}")
    values, guided = {}, False
    for f in ch["fields"]:
        kf = Path(f["file"])
        v = read_env(kf).get(f["key"])
        if not v:
            if not has_console():
                die(f"{f['key']} is missing in {kf}")
            if not guided:
                print(ch["guide"])
                guided = True
            v = (getpass.getpass if f.get("secret") else input)(f"{f['key']}: ").strip()
            if not v:
                die("nothing entered; nothing changed")
            write_env(kf, {f["key"]: v})
        if f.get("exclusive"):
            for other, b in AGENTS.items():
                if other != name and v in read_env(Path(b["env_file"])).values():
                    die(f"{f['key']} is already used by {other}; one bot token cannot serve two gateways. Put a separate one in {kf}")
        values[f["env"]] = v
    write_env(Path(a["env_file"]), values)
    patch = json.dumps(ch["config"])
    for k, v in values.items():
        patch = patch.replace("{value:" + k + "}", v)
    write_config(name, json.loads(patch))
    print(f"CONNECTED {name} {ch_name}")
    if gateway_up(name):
        gateway(name, "restart")
    else:
        print(f"start it with: ai gateway {name} start")
    return 0


def ensure_desktop(name: str):
    a, d = agent(name), agent(name)["desktop"]
    if "asset" in d:
        fetch_asset(d["asset"], ROOT)
    if "build" in d and cli(name, d["build"]).returncode:
        die(f"{name} desktop build failed")


def cmd_desktop(argv: list[str]) -> int:
    if not argv:
        die("usage: ai desktop AGENT", 2)
    name = argv[0]
    a = agent(name)
    d = a["desktop"]
    ensure_desktop(name)
    first = d.get("first_run")
    if first and not Path(first["unless_exists"]).exists():
        subprocess.run(["clip"], input=read_env(Path(a["env_file"])).get(first["clipboard_secret"], ""), text=True)
        print(first["text"])
    detach(d["run_exe"] if "run_exe" in d else [*a["cli"], *d["run_cli"]], agent_env(a), d["log"])
    return 0


def cmd_install(argv: list[str]) -> int:
    if len(argv) != 1:
        die("usage: ai install hermes|openclaw|llm", 2)
    name = argv[0]
    if name == "llm":
        for x in read_json(Path(REG["llm"]["assets"]))["files"]:
            fetch_asset(x, Path(REG["llm"]["assets_base"]))
        return cmd_model(["pull", selection()["model"]])
    a = agent(name)
    ins = a["install"]
    Path(a["home"]).mkdir(parents=True, exist_ok=True)
    if ins["kind"] == "npm":
        if subprocess.call(["npm.cmd", "install", "--prefix", ins["prefix"], "--no-audit", "--no-fund"], env=agent_env(a)):
            die("npm install failed")
    elif not installed(a):
        script = Path(os.environ["TEMP"]) / f"{name}-install.ps1"
        script.unlink(missing_ok=True)  # fetch keeps an existing file unchecked
        fetch(ins["url"], script, ins["sha256"])
        if subprocess.call(["pwsh", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *ins["args"]], env=agent_env(a)):
            die(f"{name} install failed")
    if ins.get("drop_user_path"):
        drop_user_path(ins["drop_user_path"])
    env_file = Path(a["env_file"])
    have = read_env(env_file)
    new = {k: secrets.token_urlsafe(32) for k in a.get("generated_secrets", []) if k not in have}
    if new:
        write_env(env_file, new)
    if a.get("base_config"):
        write_config(name, a["base_config"])
    if a.get("owner_files") and Path(a["owner_files"]).is_dir():
        copy_owner_files(Path(a["owner_files"]), Path(a["home"]))
    apply_selection(selection(), name)
    print(f"INSTALLED {name}")
    return 0


def copy_owner_files(src: Path, home: Path):
    """The owner copy wins; a differing live file is kept under backups/owner-files first."""
    for f in (x for x in src.rglob("*") if x.is_file()):
        rel = f.relative_to(src)
        dst = home / rel
        if dst.exists():
            if dst.read_bytes() == f.read_bytes():
                continue
            (home / "backups/owner-files" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dst, home / "backups/owner-files" / rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dst)
        print(f"OWNER_FILE {rel}")


def drop_user_path(folder: str):
    """The bare exe would use the wrong home folder, so only the .cmd wrappers are entry points."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_WRITE) as k:
        value, kind = winreg.QueryValueEx(k, "Path")
        keep = [p for p in value.split(";") if os.path.normcase(os.path.normpath(p or ".")) != os.path.normcase(os.path.normpath(folder))]
        if ";".join(keep) != value:
            winreg.SetValueEx(k, "Path", 0, kind, ";".join(keep))
            print(f"USER_PATH removed {folder}")


def cmd_autostart(argv: list[str]) -> int:
    vbs = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/AI_Agent_Gateway.vbs"
    if not argv:
        print(vbs.read_text(encoding="utf-8") if vbs.exists() else "autostart is off")
        return 0
    if argv == ["off"]:
        vbs.unlink(missing_ok=True)
        print("AUTOSTART off")
        return 0
    run = [f'sh.Run "cmd /c """"{ROOT / "ai.cmd"}"" gateway {n} start""", 0, True' for n in argv if agent(n)]
    write_text(vbs, "\r\n".join(["' AI_Agent gateways at login (written by: ai autostart).", 'Set sh = CreateObject("WScript.Shell")', *run]) + "\r\n")
    print(f"AUTOSTART {' '.join(argv)}: {vbs}")
    return 0


def cmd_status(argv: list[str]) -> int:
    sel = selection()
    m = get_model(sel["model"])
    out = {"model": sel["model"], "llm_up": port_open(m["port"]), "agents": {}}
    for n, a in AGENTS.items():
        env = read_env(Path(a["env_file"]))
        out["agents"][n] = {"installed": installed(a), "gateway_up": gateway_up(n), "effort": sel["effort"][n],
                            "channels": [c for c, d in a["channels"].items() if all(env.get(f["env"]) for f in d["fields"])]}
    if "--json" in argv:
        print(json.dumps(out))
        return 0
    print(f"LLM      {sel['model']} ({m['alias']}) {'UP' if out['llm_up'] else 'DOWN'}")
    for n, s in out["agents"].items():
        print(f"{n:<8} {'installed' if s['installed'] else 'NOT INSTALLED':<13} gateway={'UP' if s['gateway_up'] else 'DOWN'} effort={s['effort']} channels={','.join(s['channels']) or 'none'}")
    return 0


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("help", [])
    if cmd == "run":
        return cli(rest[0], rest[1:]).returncode if rest else die("usage: ai run AGENT [ARGS...]", 2)
    if cmd == "gateway":
        if len(rest) != 2 or rest[1] not in ("start", "stop", "restart", "status"):
            die("usage: ai gateway AGENT start|stop|restart|status", 2)
        return gateway(*rest)
    commands = {"status": cmd_status, "install": cmd_install, "connect": cmd_connect, "desktop": cmd_desktop, "autostart": cmd_autostart,
                "llm": cmd_llm, "model": cmd_model, "effort": cmd_effort}
    if cmd not in commands:
        print(__doc__)
        return 0 if cmd in ("help", "-h", "--help") else 2
    return commands[cmd](rest)


def wrapper_args() -> list[str]:
    """Arguments the .cmd wrappers pass in AI_ARGS, split by the Windows command-line rules."""
    import ctypes
    line = os.environ.pop("AI_ARGS", "")
    if not line.strip():
        return []
    split = ctypes.windll.shell32.CommandLineToArgvW
    split.restype = ctypes.POINTER(ctypes.c_wchar_p)
    n = ctypes.c_int()
    argv = split(ctypes.c_wchar_p("x " + line), ctypes.byref(n))
    return [argv[i] for i in range(1, n.value)]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] + wrapper_args()))
