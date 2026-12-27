"""Offline event-level tests using invented commands, paths, and transcript usage."""

import io
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import guard


@pytest.fixture
def test_directory(request):
    scratch = os.environ.get("GUARD_TEST_SCRATCH")
    if not scratch:
        return request.getfixturevalue("tmp_path")
    # A managed Windows sandbox may deny access to pytest's owner-only directories.
    path = Path(scratch) / f"case-{uuid.uuid4().hex}"
    path.mkdir()
    return path


@pytest.fixture
def hook(monkeypatch, test_directory, capsys):
    monkeypatch.setattr(guard, "_temp_directory", lambda: test_directory)
    config_path = test_directory / "guard.toml"
    shipped = guard.CONFIG_PATH.read_text(encoding="utf-8")
    config_path.write_text(re.sub(r'^context_log = .*$', 'context_log = ""', shipped, flags=re.M),
                           encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_PATH", config_path)

    def run(command=None, *, tool="Bash", path=None, event="PreToolUse", **fields):
        tool_input = {"command": command} if path is None else {"file_path": path}
        payload = {
            "hook_event_name": event, "session_id": "lead-session", "tool_name": tool,
            "tool_input": tool_input, **fields,
        }
        monkeypatch.setattr(guard.sys, "stdin", io.StringIO(json.dumps(payload)))
        guard.main()
        captured = capsys.readouterr()
        response = json.loads(captured.out) if captured.out else {}
        assert not captured.err
        return response.get("hookSpecificOutput", {}), response.get("systemMessage", "").splitlines()

    return run


def denied(result, fragment):
    output, _ = result
    assert output["permissionDecision"] == "deny"
    assert fragment in output["permissionDecisionReason"]


def allowed(result):
    output, warnings = result
    assert "permissionDecision" not in output
    assert not warnings


def transcript(test_directory, tokens, name="transcript.jsonl"):
    path = test_directory / name
    path.write_text(
        json.dumps({"message": {"usage": {"input_tokens": 1,
                                         "cache_read_input_tokens": tokens - 2,
                                         "cache_creation_input_tokens": 1}}}) + "\n"
        + '{"message": {"usage": null}}\n',
        encoding="utf-8",
    )
    return str(path)


@pytest.mark.parametrize("command", [
    "cd somewhere", "  cd 'some where' && echo ok", "'cd' somewhere", "MODE=test cd somewhere",
])
def test_leading_directory_refused(hook, command):
    denied(hook(command), "no leading `cd`")


@pytest.mark.parametrize("command", [
    "echo 'cd elsewhere'", "echo 'cd' elsewhere", "cat views/cd/history.log",
    "git commit -m 'cd elsewhere; cd next'", "echo start && cd elsewhere",
    "(cd somewhere && echo ok)", "cat <<'DONE'\ncd somewhere\nDONE\n",
    "echo '&&' '|' ';' '(' ')' '#'",
])
def test_directory_allowed_in_data_or_after_leading_position(hook, command):
    allowed(hook(command))


@pytest.mark.parametrize("command,tool", [
    ('cat "logs/worker run.log"', "Bash"),
    ("true && cat logs/worker.log", "Bash"),
    ("false || (cat logs/worker.log)", "Bash"),
    ("echo ready; cat logs/worker.log", "Bash"),
    ("cat logs/worker.log | wc -l", "Bash"),
    ("# sample\ncat logs/worker.log", "Bash"),
    ("rg -n 'needle' logs/worker.log", "Bash"),
    ("grep -e needle logs/worker.log", "Bash"),
    ("sed -n 'p' logs/worker.log", "Bash"),
    ("tail -n 5 logs/worker.log", "Bash"),
    ("tail -n 5 -f logs/worker.log", "Bash"),
    ("cat -A -e -T logs/worker.log", "Bash"),
    ('bash -c "tail -5 logs/worker.log"', "Bash"),
    ('sh -c "tail -5 logs/worker.log"', "Bash"),
    ("sudo -u somebody tail -5 logs/worker.log", "Bash"),
    ("timeout -s TERM 30 tail -5 logs/worker.log", "Bash"),
    ("env -u VARIABLE COLOR=never tail -5 logs/worker.log", "Bash"),
    ("nohup tail -5 logs/worker.log", "Bash"),
    ("(timeout 30 tail -5 logs/worker.log | head -20)", "Bash"),
    ("tail -5 < logs/worker.log", "Bash"),
    ("/usr/bin/tail -5 logs/worker.log", "Bash"),
    ("./tail.exe -5 logs/worker.log", "Bash"),
    ("$c = Get-Content logs/worker.log", "PowerShell"),
    ('pwsh -NoProfile -Command "$c = Get-Content logs/worker.log"', "Bash"),
    ("waitfor.py logs/worker.log mark.log", "Bash"),
    ("waitfor.py --timeout 30 logs/worker.log mark.log", "Bash"),
    ("nohup python -I ./waitfor.py logs/worker.log mark.log", "Bash"),
    ("MODE=test cat logs/worker.log", "Bash"),
    (r"Get-Content -literalpath 'C:\path\to\fake dir\worker.log' -Tail 5", "PowerShell"),
    (r"Get-Content -LiteralPath:'C:\path\to\fake dir\worker.log'", "PowerShell"),
    ("& 'Get-Content' logs/worker.log", "PowerShell"),
])
def test_parsed_lookup_counts_read_operands(hook, command, tool):
    name = "worker run.log" if "worker run.log" in command else "worker.log"
    for _ in range(3):
        allowed(hook(tool="Read", path=f"logs/{name}"))
    result = hook(command, tool=tool)
    if "waitfor.py" in command:
        allowed(result)
    else:
        denied(result, f"{name} already ran 3x")


@pytest.mark.parametrize("command,tool", [
    ("echo 'tail worker.log'", "Bash"),
    ("echo 'tail' worker.log", "Bash"),
    ("echo ./tail worker.log", "Bash"),
    ("git commit -m 'tail worker.log; cat worker.log'", "Bash"),
    ("rg 'tail worker.log' source.py", "Bash"),
    ("echo worker.log > worker.log", "Bash"),
    ("tail -5 <<< worker.log", "Bash"),
    ("tail -5 other.log > worker.log", "Bash"),
    ("rg -A 2 -t worker.log source.py", "Bash"),
    ("grep -f worker.log source.py", "Bash"),
    ("sudo -u worker.log tail -5 other.log", "Bash"),
    ("env -u worker.log tail -5 other.log", "Bash"),
    ("nohup echo tail worker.log", "Bash"),
    ('bash -c "echo tail worker.log"', "Bash"),
    ('pwsh -Command "Write-Output tail worker.log"', "PowerShell"),
    ("echo tail.exe worker.log", "Bash"),
    ("$c = Write-Output Get-Content worker.log", "PowerShell"),
    ("waitfor.py other.log worker.log", "Bash"),
    ("waitfor.py --timeout 30 other.log worker.log", "Bash"),
    ("cat <<'END'\ntail worker.log\nEND\n", "Bash"),
    ("cat @'\ntail worker.log\n'@", "PowerShell"),
])
def test_lookup_ignores_rule_words_in_data(hook, command, tool):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    allowed(hook(command, tool=tool))
    denied(hook(tool="Read", path="worker.log"), "worker.log already ran 3x")


def test_multiple_heredocs_and_command_after_body(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="actual.log"))
    command = "cat <<'ONE' 3<<-TWO\ncat ignored.log\nONE\n\tcd other\n\tTWO\ncat actual.log"
    denied(hook(command), "actual.log already ran 3x")


def test_exact_command_and_argument_boundary(hook):
    for command in ("echo 'two words'", 'echo "two words"', "echo two\\ words"):
        allowed(hook(command))
    allowed(hook("echo two words"))
    allowed(hook("true && echo 'two words'"))
    denied(hook("echo 'two words'"), "this exact command already ran 3x")


@pytest.mark.parametrize("template", [
    "git -C repo{n} status | head -20",
    "ls d{n} && echo x",
    "git add f{n} && git commit -q -m m{n} && git log --oneline | head -3",
    "ls d{n} | tail -3",
])
def test_full_call_identity_ignores_shared_segments(hook, template):
    for number in range(4):
        allowed(hook(template.format(n=number)))
    for _ in range(2):
        allowed(hook(template.format(n=0)))
    denied(hook(template.format(n=0)), "this exact command already ran 3x")


def test_full_call_identity_preserves_operators(hook):
    for operator in ("|", "&&", "||", ";"):
        allowed(hook(f"echo x {operator} head -20"))


@pytest.mark.parametrize("template", [
    "tail -n {n} -f run.log",
    "bash -c 'tail -n {n} run.log'",
    "timeout {n} env MODE=read nohup tail -f run.log",
    "(tail -n {n} < run.log | head -20)",
])
def test_same_target_counts_across_varying_commands(hook, template):
    for number in range(1, 4):
        allowed(hook(template.format(n=number)))
    denied(hook(template.format(n=4)), "run.log already ran 3x")


def test_shared_pipeline_and_wait_marker_do_not_link_different_files(hook):
    for number in range(4):
        allowed(hook(f"tail -f run{number}.log | head -20"))
        allowed(hook(f"waitfor.py run{number}.log marker.log"))


def test_same_target_counts_once_in_a_call(hook):
    for _ in range(3):
        allowed(hook("cat run.log | grep needle run.log"))
    denied(hook("tail run.log"), "run.log already ran 3x")


def test_wait_remedy_is_never_counted(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="run.log"))
    for _ in range(6):
        allowed(hook("python waitfor.py run.log DONE"))
    denied(hook(tool="Read", path="run.log"), "run.log already ran 3x")


def test_here_document_content_distinguishes_commands(hook):
    for number in range(4):
        allowed(hook(f"cat <<END\nreport number {number}\nEND\n"))


def test_polling_is_per_agent_and_resets_per_prompt(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    allowed(hook("cat worker.log", agent_id="worker", agent_type="analyst"))
    denied(hook(tool="Read", path="worker.log"), "Wait with one background `waitfor.py FILE MARKER`")
    allowed(hook("cat worker.log", agent_id="worker", agent_type="other-type"))
    allowed(hook("cat worker.log", agent_id="worker"))
    denied(hook("cat worker.log", agent_id="worker"), "worker.log already ran 3x")
    allowed(hook(event="UserPromptSubmit"))
    allowed(hook(tool="Read", path="worker.log"))
    allowed(hook("cat worker.log", agent_id="worker"))


def test_agent_type_fallback_isolated_from_id_and_session(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log", agent_id="", agent_type="shared"))
    allowed(hook(tool="Read", path="worker.log", agent_id="shared", agent_type="shared"))
    allowed(hook(tool="Read", path="worker.log", session_id="shared"))
    denied(hook(tool="Read", path="worker.log", agent_type="shared"), "worker.log already ran 3x")


def test_notice_once_per_agent_across_events(hook, test_directory):
    below = transcript(test_directory, 179_999, "below.jsonl")
    above = transcript(test_directory, 180_000)
    assert hook("echo below", transcript_path=below) == ({}, [])
    subagent, warnings = hook("echo above", transcript_path=above, agent_id="worker")
    assert "additionalContext" not in subagent
    assert not warnings
    notice, warnings = hook("echo above", transcript_path=above)
    assert "180,000" in notice["additionalContext"]
    assert "handoff" in notice["additionalContext"]
    assert "permissionDecision" not in notice
    assert not warnings
    lead, warnings = hook(event="UserPromptSubmit", transcript_path=above, session_id="new-lead")
    assert "additionalContext" in lead
    assert not warnings
    assert hook("echo next", transcript_path=above) == ({}, [])
    assert hook("echo next", transcript_path=above, agent_id="worker") == ({}, [])
    by_type, _ = hook("echo next", transcript_path=above, agent_type="worker")
    assert "additionalContext" in by_type
    assert hook("echo next again", transcript_path=above, agent_type="worker") == ({}, [])
    other, _ = hook(event="UserPromptSubmit", session_id="other", transcript_path=above)
    assert "additionalContext" in other
    assert hook("echo later", session_id="other", transcript_path=above) == ({}, [])


def test_notice_state_is_pruned_with_session(hook, test_directory, monkeypatch):
    config_path = test_directory / "small.toml"
    config_path.write_text("state_file_cap = 1\n", encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_PATH", config_path)
    above = transcript(test_directory, 90_000)
    notice, _ = hook("echo first", transcript_path=above)
    assert "additionalContext" in notice
    allowed(hook("echo next", session_id="other"))
    directory = test_directory / guard.DEFAULTS["state_directory"]
    assert not guard._state_path(directory, "lead-session").exists()
    assert not (directory / "notices").exists()
    again, _ = hook("echo return", transcript_path=above)
    assert "additionalContext" in again


@pytest.mark.parametrize("command,tool", [
    ("echo hello", "Bash"), (None, "Read"), (None, "Edit"), (None, "Write"),
])
def test_high_context_only_notices_once(hook, test_directory, command, tool):
    usage = transcript(test_directory, 250_000)
    output, warnings = hook(command, tool=tool, transcript_path=usage)
    assert "250,000 tokens >= 180,000" in output["additionalContext"]
    assert "permissionDecision" not in output
    assert not warnings
    allowed(hook(command, tool=tool, transcript_path=usage))


@pytest.mark.parametrize("contents", [None, "poll_limit = [", 'poll_limit = "three"', "poll_limit = 0", b"\xff"])
def test_missing_or_bad_config_warns_once_and_uses_defaults(hook, monkeypatch, test_directory, contents):
    path = test_directory / "bad.toml"
    monkeypatch.setattr(guard, "CONFIG_PATH", path)
    if isinstance(contents, bytes):
        path.write_bytes(contents)
    elif contents is not None:
        path.write_text(contents, encoding="utf-8")
    result = hook("cd sample")
    denied(result, "no leading")
    assert len(result[1]) == 1
    assert "using built-in defaults" in result[1][0]


def test_parse_failure_uses_legacy_text_and_labels_refusal(hook):
    result = hook("cd 'sample")
    denied(result, "no leading")
    denied(result, "used legacy text rules")
    assert result[1] == ["guard: shell parsing failed; used legacy text rules."]


def test_parse_failure_does_not_count_named_files(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    output, _ = hook("tail other.log; rm worker.log; echo 'open")
    assert "permissionDecision" not in output
    denied(hook(tool="Read", path="worker.log"), "worker.log already ran 3x")


def test_parse_failure_still_counts_the_exact_command(hook):
    for _ in range(3):
        output, _ = hook("tail worker.log; echo 'open")
        assert "permissionDecision" not in output
    denied(hook("tail worker.log; echo 'open"), "this exact command already ran 3x")


@pytest.mark.parametrize("command", ["echo 'open", "cat <<END\nunfinished", "echo ready &&", "(echo x"])
def test_parse_failure_labels_allowed_call(hook, command):
    output, warnings = hook(command)
    assert not output
    assert not warnings


@pytest.mark.parametrize("prefix", ["time", "nice -n 2", "xargs -n 1", "command"])
def test_configured_wrappers_preserve_lookup_detection(hook, prefix):
    for _ in range(3):
        allowed(hook(f"{prefix} tail run.log"))
    denied(hook(f"{prefix} tail run.log"), "run.log already ran 3x")


def test_internal_hook_error_fails_open(hook, monkeypatch):
    def broken(*args):
        raise RuntimeError("invented failure")

    monkeypatch.setattr(guard, "_save", broken)
    for _ in range(4):
        output, warnings = hook("echo sample")
        assert not output
        assert warnings == ["guard: internal hook error; allowing tool use."]
    monkeypatch.setattr(guard, "_prune", broken)
    output, warnings = hook("cd sample")
    assert not output
    assert warnings == ["guard: internal hook error; allowing tool use."]


def test_parallel_calls_keep_counter_updates(test_directory):
    env = os.environ | {"TEMP": str(test_directory), "TMP": str(test_directory),
                        "TMPDIR": str(test_directory)}
    event = json.dumps({
        "hook_event_name": "PreToolUse", "tool_name": "Read", "session_id": "parallel",
        "tool_input": {"file_path": "parallel.log"},
    })

    def call(_):
        process = subprocess.run([sys.executable, guard.__file__], input=event, text=True,
                                 capture_output=True, check=True, timeout=3, env=env)
        assert not process.stderr
        response = json.loads(process.stdout) if process.stdout else {}
        assert "systemMessage" not in response
        return response.get("hookSpecificOutput", {}).get("permissionDecision")

    with ThreadPoolExecutor(max_workers=8) as pool:
        decisions = list(pool.map(call, range(8)))
    assert decisions.count(None) == 3
    assert decisions.count("deny") == 5


def test_lock_contention_allows_with_one_warning(hook, test_directory):
    for _ in range(2):
        allowed(hook("tail run.log"))
    directory = test_directory / guard.DEFAULTS["state_directory"]
    with guard._state_lock(directory) as locked:
        assert locked
        started = time.perf_counter()
        result = hook("tail run.log")
        elapsed = time.perf_counter() - started
    # Allow scheduler jitter around the 190 ms acquisition deadline.
    assert 0.15 <= elapsed < 0.35
    assert result == ({}, ["guard: state lock timed out; allowing tool use."])
    allowed(hook("tail run.log"))
    denied(hook("tail run.log"), "run.log already ran 3x")


def test_abandoned_staging_file_is_removed(hook, test_directory):
    directory = test_directory / guard.DEFAULTS["state_directory"]
    directory.mkdir()
    stale = directory / ".state.tmp"
    stale.write_text("partial save", encoding="utf-8")
    allowed(hook(event="UserPromptSubmit"))
    assert not stale.exists()
    for _ in range(3):
        allowed(hook("tail run.log"))
    assert not stale.exists()
    denied(hook("tail run.log"), "run.log already ran 3x")


def test_context_csv_requires_data_opt_in(hook, test_directory, monkeypatch):
    config_path = test_directory / "logging.toml"
    monkeypatch.setattr(guard, "CONFIG_PATH", config_path)
    csv = test_directory / "context.csv"
    usage = transcript(test_directory, 5000)
    config_path.write_text("", encoding="utf-8")
    allowed(hook(event="UserPromptSubmit", transcript_path=usage))
    assert not csv.exists()
    config_path.write_text(f"context_log = {json.dumps(csv.as_posix())}\n", encoding="utf-8")
    allowed(hook("echo next", transcript_path=usage))
    assert not csv.exists()
    allowed(hook(event="UserPromptSubmit", transcript_path=usage))
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d,lead-ses,5000\n",
                        csv.read_text(encoding="utf-8"))


def test_data_controls_limits_agent_order_state_and_pruning(hook, test_directory, monkeypatch):
    path = test_directory / "override.toml"
    path.write_text(
        'state_directory = "invented-state"\nstate_file_cap = 2\npoll_limit = 1\n'
        'context_notice_tokens = 42\nagent_fields = ["agent_type", "agent_id", "session_id"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(guard, "CONFIG_PATH", path)
    usage = transcript(test_directory, 42)
    first, _ = hook("cat work.log", agent_type="type", transcript_path=usage)
    assert "42 tokens" in first["additionalContext"]
    denied(hook("cat work.log", agent_type="type", agent_id="two"), "already ran 1x")
    allowed(hook("echo second", session_id="second"))
    current_state = test_directory / "invented-state"
    old = guard._state_path(current_state, "lead-session")
    second = guard._state_path(current_state, "second")
    assert old.exists() and second.exists()
    os.utime(old, (1, 1))
    allowed(hook("echo third", session_id="third"))
    assert set(current_state.glob("session-*.json")) == {
        second, guard._state_path(current_state, "third"),
    }


def test_shipped_config_is_valid():
    config, warning = guard._config()
    assert warning is None
    assert set(config) == set(tomllib.loads(Path(guard.CONFIG_PATH).read_text(encoding="utf-8")))
    assert config["context_log"] == "{{SYSTEM}}/data/logs/claude-context.csv"
    assert guard.DEFAULTS["context_log"] == ""


def test_install_check_replacements_match_shipped_data():
    root = Path(guard.__file__).parent
    checks = tomllib.loads((root / "env_checks.toml").read_text(encoding="utf-8"))["check"]
    install = {key: check[key] for check, key in (
        (next(check for check in checks if check.get("id") == "guard-state-files"), "targets"),
        (next(check for check in checks if check.get("id") == "guard-above-compact"), "values"),
    )}
    check = install["values"][0]
    filename = check["file"].removeprefix("{C}/hooks/")
    assert filename == "guard.toml"
    assert re.search(check["pattern"], "CTX_WARN = 200_000", re.M) is None
    data = (root / filename).read_text(encoding="utf-8")
    match = re.search(check["pattern"], data, re.M)
    assert int(match[1]) == 180_000
    config = tomllib.loads(data)
    assert install["targets"] == ["{SYS}/data/temp/" + config["state_directory"]]
    assert install["targets"] != ["{SYS}/data/temp/cc-guard"]

