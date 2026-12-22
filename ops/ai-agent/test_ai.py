"""Tests for ai.py on a throwaway copy of the kit: no network, no real agents, no real keys."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent


@pytest.fixture
def kit(tmp_path):
    root = tmp_path / "ws" / "AI_Agent"
    (root / "localai").mkdir(parents=True)
    for f in ("ai.py", "agents.json", "localai/llm-profiles.json"):
        shutil.copy2(KIT / f, root / f)
    # A fake OpenClaw CLI records what it is asked to write.
    reg = json.loads((root / "agents.json").read_text("utf-8"))
    fake = root / "fake.py"
    fake.write_text("import sys,pathlib\npathlib.Path(__file__).with_name('calls.txt').open('a',encoding='utf-8')"
                    ".write(' '.join(sys.argv[1:])+'|'+(sys.stdin.read() if '--stdin' in sys.argv else '')+'\\n')\n", "utf-8")
    reg["agents"]["openclaw"]["cli"] = [sys.executable, str(fake)]
    reg["agents"]["openclaw"]["gateway"]["port"] = 1  # never open
    reg["llm"]["serve"] = [sys.executable, "-c", "import sys; sys.exit(1)"]  # server is down
    (root / "agents.json").write_text(json.dumps(reg), "utf-8")
    gguf = tmp_path / "small.gguf"
    gguf.write_bytes(b"x")

    def run(*args, rc=0):
        r = subprocess.run([sys.executable, str(root / "ai.py"), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
                           env={**os.environ, "AI_KEYS_DIR": str(tmp_path / "keys"), "ENGRAM_CALLER_CWD": str(tmp_path)})
        assert r.returncode == rc, r.stdout + r.stderr
        return r.stdout + r.stderr

    run.root, run.tmp = root, tmp_path
    run.profiles = lambda: json.loads((root / "localai/llm-profiles.json").read_text("utf-8"))
    run.selection = lambda: json.loads((root / "selection.json").read_text("utf-8"))
    run.last_patch = lambda: json.loads((root / "calls.txt").read_text("utf-8").splitlines()[-1].split("|", 1)[1])
    return run


def test_model_crud_and_selection(kit):
    kit("model", "add", "small", "--from", "qwen4", "--file", "small.gguf", "context=8192", 'efforts=["low","medium"]', "can_disable=false")
    m = kit.profiles()["small"]
    assert m["args"][m["args"].index("-c") + 1] == "8192" and "sources" not in m
    assert "small" in kit("model", "list")
    out = kit("model", "use", "small")
    assert kit.selection()["model"] == "small" and "APPLIED openclaw" in out
    patch = kit.last_patch()
    assert patch["agents"]["defaults"]["model"]["primary"] == "local-llm/small"
    assert {e["id"] for e in patch["models"]["providers"]["local-llm"]["models"]} == {"small", "qwen4-35b-a3b"}
    kit("model", "rm", "small", rc=1)  # selected models are protected
    kit("model", "set", "small", "min_free_mib=4000")
    assert kit.profiles()["small"]["min_free_mib"] == 4000


def test_remove_keeps_files_outside_models_dir(kit):
    kit("model", "add", "small", "--from", "qwen4", "--file", "small.gguf")
    kit("model", "rm", "small", "--files")
    assert "small" not in kit.profiles() and (kit.tmp / "small.gguf").exists() and "_doc" in kit.profiles()


def test_effort_is_checked_against_the_model(kit):
    kit("effort", "medium", rc=1)
    kit("effort", "high", "openclaw")
    assert kit.selection()["effort"] == {"hermes": "low", "openclaw": "high"}
    assert kit.last_patch()["agents"]["defaults"]["thinkingDefault"] == "high"
    kit("effort", "off")
    assert kit.selection()["effort"] == {"hermes": "off", "openclaw": "off"}


def test_switching_to_a_model_without_the_current_effort_falls_back(kit):
    kit("effort", "xhigh")
    kit("model", "add", "small", "--from", "qwen4", "--file", "small.gguf", 'efforts=["low"]', "can_disable=false")
    assert "using 'low'" in kit("model", "use", "small")
    assert kit.selection()["effort"] == {"hermes": "low", "openclaw": "low"}


def test_connect_uses_key_files_and_rejects_a_shared_bot(kit):
    keys = kit.tmp / "keys"
    keys.mkdir()
    (keys / "telegram.env").write_text("TELEGRAM_USER_ID=42\n", "utf-8")
    assert "TELEGRAM_BOT_TOKEN is missing" in kit("connect", "openclaw", "telegram", rc=1)
    (keys / "openclaw.env").write_text("TELEGRAM_BOT_TOKEN=tok-a\n", "utf-8")
    out = kit("connect", "openclaw", "telegram")
    assert "tok-a" not in out and "tok-a" not in (kit.root / "calls.txt").read_text("utf-8")
    assert kit.last_patch()["channels"]["telegram"]["allowFrom"] == ["42"]
    assert "TELEGRAM_BOT_TOKEN=tok-a" in (kit.root / "openclaw/state/.env").read_text("utf-8")
    (kit.root / "hermes").mkdir(exist_ok=True)
    (kit.root / "hermes/.env").write_text("TELEGRAM_BOT_TOKEN=tok-a\n", "utf-8")
    assert "already used by hermes" in kit("connect", "openclaw", "telegram", rc=1)


def test_status_json(kit):
    s = json.loads(kit("status", "--json"))
    assert s["model"] == "qwen4" and set(s["agents"]) == {"hermes", "openclaw"}


def test_hermes_config_writes_only_changed_keys(kit):
    reg = json.loads((kit.root / "agents.json").read_text("utf-8"))
    h = reg["agents"]["hermes"]
    h["cli"] = reg["agents"]["openclaw"]["cli"]
    h["gateway"].update(status=["status"], stop=["stop"])
    (kit.root / "agents.json").write_text(json.dumps(reg), "utf-8")
    (kit.root / "hermes").mkdir()
    cfg = kit.root / "hermes/config.yaml"
    cfg.write_text("a: 1\n", "utf-8")
    sets = lambda: [ln for ln in (kit.root / "calls.txt").read_text("utf-8").splitlines() if ln.startswith("config set")]
    kit("effort", "high", "hermes")
    first = len(sets())
    kit("effort", "xhigh", "hermes")
    assert sets()[first:] == ["config set agent.reasoning_effort xhigh|"]
    kit("model", "add", "small", "--from", "qwen4", "--file", "small.gguf")
    kit("effort", "high", "hermes")
    assert '"small"' in (kit.root / "calls.txt").read_text("utf-8")
    kit("model", "rm", "small")
    assert "providers.qwen-local.models" in sets()[-1] and '"small"' not in sets()[-1]
    kit("effort", "xhigh", "hermes")
    before = len(sets())
    cfg.write_text("a: 2\n", "utf-8")  # changed by someone else: write everything again
    kit("effort", "xhigh", "hermes")
    assert len(sets()) == before + first


def test_wrapper_arguments_keep_quotes_and_help(kit):
    line = 'model add small --from qwen4 --file small.gguf "efforts=[]" "note=a & b" can_disable=false'
    r = subprocess.run([sys.executable, str(kit.root / "ai.py")], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "AI_ARGS": line, "ENGRAM_CALLER_CWD": str(kit.tmp)})
    assert r.returncode == 0, r.stderr
    assert kit.profiles()["small"]["efforts"] == [] and kit.profiles()["small"]["note"] == "a & b"


def test_gateway_stop_spares_a_reused_pid(kit):
    import socket
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    ours = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", str(kit.root / "fake.py")])
    try:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            reg = json.loads((kit.root / "agents.json").read_text("utf-8"))
            reg["agents"]["openclaw"]["gateway"]["port"] = s.getsockname()[1]
            (kit.root / "agents.json").write_text(json.dumps(reg), "utf-8")
            pid_file = kit.root / "openclaw/state/ai-gateway.pid"
            pid_file.parent.mkdir(parents=True, exist_ok=True)
            pid_file.write_text(str(other.pid))
            assert "is not it" in kit("gateway", "openclaw", "stop", rc=1)
            assert other.poll() is None
            pid_file.write_text(str(ours.pid))
            kit("gateway", "openclaw", "stop")
            ours.wait(10)
    finally:
        other.kill()
        ours.kill()


def test_every_download_is_pinned():
    def walk(x):
        if isinstance(x, dict):
            if "url" in x:
                assert len(x.get("sha256", "")) == 64, x["url"]
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for f in ("agents.json", "localai/assets.json", "localai/llm-profiles.json"):
        walk(json.loads((KIT / f).read_text("utf-8")))
