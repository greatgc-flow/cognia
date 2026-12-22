"""engram_env.py - run a command inside the Engram environment (PATH, AI-CLI config dirs, peerhub, tools).

Usage: python engram_env.py [--detach LOGFILE] -- CMD [ARGS...]
Env comes from Engram's own launcher.build_env (env.json-driven), plus the AI_Agent layer from
ai_agent.env.json next to this file ({root} = this folder). ENGRAM_ROOT overrides the Engram location.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGRAM = Path(os.environ.get("ENGRAM_ROOT", r"D:\Engram2"))
SYS = ENGRAM / os.environ.get("ENGRAM_SYS_DIR_NAME", "_sys")


def build() -> dict:
    sys.path.insert(0, str(SYS))
    from core.launcher import build_env  # Engram's env.json-driven builder

    env = build_env(ENGRAM, SYS)
    layer = json.loads((HERE / "ai_agent.env.json").read_text(encoding="utf-8"))
    sub = lambda v: v.replace("{root}", str(HERE))
    for k, v in layer.get("env", {}).items():
        env[k] = sub(v)
    env["PATH"] = ";".join(sub(p) for p in layer.get("path_prepend", [])) + ";" + env["PATH"]
    return env


def main(argv: list[str]) -> int:
    log = None
    if argv[:1] == ["--detach"]:
        log, argv = argv[1], argv[2:]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        print(__doc__)
        return 2
    env = build()
    if log is None:
        return subprocess.call(argv, env=env, cwd=HERE)
    Path(log).parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with open(log, "ab") as f:
        p = subprocess.Popen(argv, env=env, cwd=HERE, stdout=f, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    print(f"STARTED pid={p.pid} log={log}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
