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
            "tool_input": tool_input, "cwd": "D:/example", **fields,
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
    _, keys = guard._shell_rules(command, tool, guard.DEFAULTS, "D:/example")
    expected_key = ("file:c:/path/to/fake dir/worker.log" if "fake dir" in command else
                    "file:d:/example/logs/worker run.log" if "worker run.log" in command else
                    "file:d:/example/logs/worker.log" if "logs/worker.log" in command else
                    "file:d:/example/worker.log")
    expected = set() if "waitfor.py" in command else {expected_key}
    assert keys == expected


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
    _, keys = guard._shell_rules(command, tool, guard.DEFAULTS, "D:/example")
    expected = {"file:d:/example/other.log"} if command in {
        "tail -5 other.log > worker.log", "sudo -u worker.log tail -5 other.log",
        "env -u worker.log tail -5 other.log"} else set()
    if command == "grep -f worker.log source.py":
        expected = {"file:d:/example/worker.log"}
    assert keys == expected


def test_native_option_case_and_attached_pattern_file_values():
    config = guard.DEFAULTS
    assert guard._shell_rules("rg -F ERROR.txt README.md", "PowerShell", config,
                              "D:/example")[1] == set()
    assert guard._shell_rules("rg -fpatterns.txt README.md", "PowerShell", config,
                              "D:/example")[1] == {"file:d:/example/patterns.txt"}
    assert guard._shell_rules("grep -fpatterns.txt source.py", "Bash", config,
                              "D:/example")[1] == {"file:d:/example/patterns.txt"}
    assert guard._shell_rules("grep -f=patterns.txt README.md", "Bash", config,
                              "D:/example")[1] == {"file:d:/example/=patterns.txt"}
    assert guard._shell_rules("rg -fpatterns.txt worker.log", "PowerShell", config,
                              "D:/example")[1] == {"file:d:/example/patterns.txt",
                                                    "file:d:/example/worker.log"}


def test_grep_equals_attached_pattern_is_not_charged_to_pattern_file(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="patterns.txt", cwd="D:/example/second"))
    allowed(hook("grep -f=patterns.txt README.md", cwd="D:/example/second"))


def test_input_redirection_counts_without_a_lookup_command():
    assert guard._shell_rules("wc -l < worker.log", "Bash", guard.DEFAULTS,
                              "D:/example")[1] == {"file:d:/example/worker.log"}


@pytest.mark.parametrize("command,path", [
    ("grep -fpatterns.txt source.py", "patterns.txt"),
    ("wc -l < worker.log", "worker.log"),
])
def test_attached_pattern_and_input_redirection_reach_read_limit(hook, command, path):
    for _ in range(3):
        allowed(hook(tool="Read", path=path))
    denied(hook(command), path)


def test_multiple_heredocs_and_command_after_body(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="actual.log"))
    command = "cat <<'ONE' 3<<-TWO\ncat ignored.log\nONE\n\tcd other\n\tTWO\ncat actual.log"
    denied(hook(command), "actual.log")


def test_exact_command_and_argument_boundary(hook):
    for command in ("echo 'two words'", 'echo "two words"', "echo two\\ words"):
        allowed(hook(command))
    allowed(hook("echo two words"))
    allowed(hook("true && echo 'two words'"))
    allowed(hook("echo 'two words'"))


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
    allowed(hook(template.format(n=0)))


def test_full_call_identity_preserves_operators(hook):
    for operator in ("|", "&&", "||", ";"):
        allowed(hook(f"echo x {operator} head -20"))


@pytest.mark.parametrize("template", [
    "tail -n {n} -f run.log",
    "bash -c 'tail -f -n {n} run.log'",
    "timeout {n} env MODE=read nohup tail -f run.log",
    "(tail -f -n {n} < run.log | head -20)",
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
    denied(hook("tail run.log"), "run.log")


def test_wait_remedy_is_never_counted(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="run.log"))
    for _ in range(6):
        allowed(hook("python waitfor.py run.log DONE"))
    denied(hook(tool="Read", path="run.log"), "run.log")


def test_here_document_content_distinguishes_commands(hook):
    for number in range(4):
        allowed(hook(f"cat <<END\nreport number {number}\nEND\n"))


def test_read_count_is_per_agent_and_resets_per_prompt(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    allowed(hook("cat worker.log", agent_id="worker", agent_type="analyst"))
    denied(hook(tool="Read", path="worker.log"), "worker.log")
    allowed(hook("cat worker.log", agent_id="worker", agent_type="other-type"))
    allowed(hook("cat worker.log", agent_id="worker"))
    denied(hook("cat worker.log", agent_id="worker"), "worker.log")
    allowed(hook(event="UserPromptSubmit"))
    allowed(hook(tool="Read", path="worker.log"))
    allowed(hook("cat worker.log", agent_id="worker"))


def test_agent_type_fallback_isolated_from_id_and_session(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log", agent_id="", agent_type="shared"))
    allowed(hook(tool="Read", path="worker.log", agent_id="shared", agent_type="shared"))
    allowed(hook(tool="Read", path="worker.log", session_id="shared"))
    denied(hook(tool="Read", path="worker.log", agent_type="shared"), "worker.log")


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
    assert "additionalContext" not in by_type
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
    old_path = guard._state_path(test_directory / guard.DEFAULTS["state_directory"], "lead-session")
    os.utime(old_path, (1, 1))
    allowed(hook("tail -f other.log", session_id="other"))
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


def test_parse_failure_does_not_count_named_files(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    output, _ = hook("tail other.log; rm worker.log; echo 'open")
    assert "permissionDecision" not in output
    state_dir = guard._temp_directory() / guard.DEFAULTS["state_directory"]
    state = guard._load(guard._state_path(state_dir, "lead-session"))
    key = guard._file_key("worker.log", guard.DEFAULTS, "D:/example")
    assert state["agents"][json.dumps(("session_id", "lead-session"))][key] == 3
    denied(hook(tool="Read", path="worker.log"), "worker.log")


def test_repeated_malformed_commands_pass_without_counting(hook):
    for _ in range(3):
        output, _ = hook("tail worker.log; echo 'open")
        assert "permissionDecision" not in output
    allowed(hook("tail worker.log; echo 'open"))


@pytest.mark.parametrize("command", ["tail -fn 5 worker.log", "tail -qf worker.log",
                                      "tail -n 5 -- -f worker.log"])
def test_follow_option_spellings_do_not_change_read_limit(hook, command):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    denied(hook(command), "worker.log")


@pytest.mark.parametrize("command", ["echo 'open", "cat <<END\nunfinished", "echo ready &&", "(echo x"])
def test_malformed_commands_are_silently_allowed(hook, command):
    output, warnings = hook(command)
    assert not output
    assert not warnings


@pytest.mark.parametrize("prefix", ["time", "nice -n 2", "xargs -n 1", "command"])
def test_configured_wrappers_preserve_lookup_detection(hook, prefix):
    for _ in range(3):
        allowed(hook(f"{prefix} tail -f run.log"))
    denied(hook(f"{prefix} tail -f run.log"), "run.log already ran 3x")


def test_internal_hook_error_fails_open(hook, monkeypatch):
    def broken(*args):
        raise RuntimeError("invented failure")

    monkeypatch.setattr(guard, "_save", broken)
    for _ in range(4):
        output, warnings = hook("tail -f sample.log")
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
        "tool_input": {"file_path": "parallel.log"}, "cwd": "D:/example",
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
        allowed(hook("tail -f run.log"))
    directory = test_directory / guard.DEFAULTS["state_directory"]
    with guard._state_lock(directory) as locked:
        assert locked
        started = time.perf_counter()
        result = hook("tail run.log")
        elapsed = time.perf_counter() - started
    # Allow scheduler jitter around the 190 ms acquisition deadline.
    assert 0.15 <= elapsed < 0.35
    assert result == ({}, ["guard: state lock timed out; allowing tool use."])
    allowed(hook("tail -f run.log"))
    denied(hook("tail -f run.log"), "run.log already ran 3x")


def test_abandoned_staging_file_is_removed(hook, test_directory):
    directory = test_directory / guard.DEFAULTS["state_directory"]
    directory.mkdir()
    stale = directory / ".state.tmp"
    stale.write_text("partial save", encoding="utf-8")
    allowed(hook(event="UserPromptSubmit"))
    assert not stale.exists()
    for _ in range(3):
        allowed(hook("tail -f run.log"))
    assert not stale.exists()
    denied(hook("tail -f run.log"), "run.log already ran 3x")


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
    denied(hook("cat work.log", agent_type="type", agent_id="two"), "work.log")
    allowed(hook("tail -f second.log", session_id="second"))
    current_state = test_directory / "invented-state"
    old = guard._state_path(current_state, "lead-session")
    second = guard._state_path(current_state, "second")
    assert old.exists() and second.exists()
    os.utime(old, (1, 1))
    allowed(hook("tail -f third.log", session_id="third"))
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
    if not (root / "env_checks.toml").exists():
        pytest.skip("env_checks.toml is not among the supplied copies")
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


def test_file_counts_use_resolved_full_path(hook, test_directory):
    first = str(test_directory / "one" / "shared.log")
    second = str(test_directory / "two" / "shared.log")
    for _ in range(3):
        allowed(hook(tool="Read", path=first, cwd=str(test_directory)))
    assert guard._file_key(first, guard.DEFAULTS, str(test_directory)) == guard._file_key(
        first.replace("/", "\\"), guard.DEFAULTS, str(test_directory))
    state_dir = test_directory / guard.DEFAULTS["state_directory"]
    state = guard._load(guard._state_path(state_dir, "lead-session"))
    assert state["agents"][json.dumps(("session_id", "lead-session"))][
        guard._file_key(first, guard.DEFAULTS, str(test_directory))] == 3
    assert guard._shell_rules("tail " + Path(first).as_posix(), "Bash", guard.DEFAULTS,
                              str(test_directory))[1] == {guard._file_key(first, guard.DEFAULTS, str(test_directory))}
    allowed(hook("tail -f " + Path(second).as_posix(), cwd=str(test_directory)))
    denied(hook("tail -f " + Path(first).as_posix(), cwd=str(test_directory)), "shared.log")


def test_relative_and_cd_paths_share_one_key(hook, test_directory):
    absolute = (test_directory / "logs" / "same.txt").as_posix()
    for _ in range(3):
        allowed(hook("cat logs/same.txt", cwd=str(test_directory)))
    denied(hook(f"(cd {test_directory.as_posix()} && tail -f logs/same.txt)"), "same.txt")
    assert guard._file_key("D:/example/Logs/SAME.txt", guard.DEFAULTS) == guard._file_key("d:\\example\\logs\\same.txt", guard.DEFAULTS)
    assert guard._file_key("/d/example/logs/same.txt", guard.DEFAULTS) == guard._file_key("D:/example/logs/same.txt", guard.DEFAULTS)
    assert guard._file_key("$ROOT/same.txt", guard.DEFAULTS) is None


def test_ordinary_repeated_commands_are_not_denied(hook):
    for _ in range(8):
        allowed(hook("echo ordinary-repeat"))


def test_lead_notice_uses_registered_handoff(hook, test_directory, monkeypatch):
    registration = test_directory / "leads.json"
    registration.write_text(json.dumps({"cognia": {"handoff": "D:/example/private/handoff.md"}}), encoding="utf-8")
    cfg = test_directory / "notice.toml"
    cfg.write_text(f'handoff_registration = {json.dumps(str(registration))}\n', encoding="utf-8")
    # The fixture uses only invented registration data.
    monkeypatch.setattr(guard, "CONFIG_PATH", cfg)
    usage = transcript(test_directory, 180_000)
    output, _ = hook("echo context", transcript_path=usage)
    text = output["additionalContext"]
    assert "D:/example/private/handoff.md" in text
    assert "commit" not in text.casefold()
    assert "resume" in text.casefold()


def test_noticed_session_skips_transcript_tail(hook, test_directory, monkeypatch):
    usage = transcript(test_directory, 180_000)
    hook("echo first", transcript_path=usage)
    def should_not_read(*args):
        raise AssertionError("transcript was read after notice")
    monkeypatch.setattr(guard, "_context_tokens", should_not_read)
    allowed(hook("echo next", transcript_path=usage))


def test_session_notice_skips_transcript_for_other_agents(hook, test_directory, monkeypatch):
    usage = transcript(test_directory, 180_000)
    notice, _ = hook("echo first", transcript_path=usage)
    assert "additionalContext" in notice

    def should_not_read(*args):
        raise AssertionError("noticed session was sampled again")

    monkeypatch.setattr(guard, "_context_tokens", should_not_read)
    allowed(hook("echo worker", transcript_path=usage, agent_id="worker", agent_type="worker"))


def test_fourth_tracked_read_is_denied_across_tools_and_without_follow(hook):
    for _ in range(3):
        allowed(hook("cat worker.log"))
    denied(hook(tool="Read", path="worker.log"), "worker.log")


def test_directory_resolution_is_only_leading_literal_scope(hook, test_directory):
    cwd = "D:/example/second"
    for _ in range(3):
        allowed(hook("cat D:/example/first/worker.log", cwd=cwd))
    for command in ("(cd D:/example/first && echo OK); cat worker.log \")\"",
                    "(cd D:/example/first; cat worker.log)",
                    "(cd D:/example/first < worker.log && echo OK)"):
        allowed(hook(command, cwd=cwd))
    for command in ("cat $ROOT/worker.log", "(cd $ROOT && cat worker.log)",
                    "(cd - && cat worker.log)", "cat ~/worker.log", "cat D:worker.log"):
        assert guard._shell_rules(command, "Bash", guard.DEFAULTS, cwd)[1] == set()


@pytest.mark.parametrize("cwd,command", [
    (None, "cat worker.log"), ("relative", "cat worker.log"),
    ("D:/example/second", "(cd D:/example/first && echo OK); (cat worker.log)"),
    ("D:/example/hook", "(cd /tmp && cat worker.log)"),
    ("D:/example/hook", "(cd D:logs && cat worker.log)"),
    ("D:/example/hook", "env -C D:/example/first cat worker.log"),
    ("D:/example/hook", "env --chdir=D:/example/first cat worker.log"),
])
def test_unknown_or_multiple_directory_scopes_have_no_file_keys(cwd, command):
    assert guard._shell_rules(command, "Bash", guard.DEFAULTS, cwd)[1] == set()


def test_one_resolver_handles_hook_cwd_cd_and_absolute_operands():
    assert guard._file_key("worker.log", guard.DEFAULTS, "/d/example") == "file:d:/example/worker.log"
    assert guard._file_key("D:/example/worker.log", guard.DEFAULTS) == "file:d:/example/worker.log"
    assert guard._file_key("worker.log", guard.DEFAULTS, "D:invented") is None
    assert guard._file_key("D:/example/worker.log", guard.DEFAULTS, "relative") == "file:d:/example/worker.log"
    assert guard._shell_rules("(cd /d/example && cat worker.log)", "Bash",
                              guard.DEFAULTS, "relative")[1] == {"file:d:/example/worker.log"}
    assert guard._shell_rules("(cd 'D:/example/some path' && cat worker.log)", "Bash",
                              guard.DEFAULTS)[1] == set()


def test_drive_aliases_share_identity_with_literal_subshell(hook):
    config = guard.DEFAULTS
    expected = guard._file_key("D:/example/worker.log", config)
    for spelling in ("/d/example/worker.log", "d:\\example\\worker.log"):
        assert guard._file_key(spelling, config) == expected
    _, keys = guard._shell_rules("(cd /d/example && cat worker.log)", "Bash", config)
    assert keys == {expected}


def test_hook_resolves_drive_mount_for_subshell_read(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="D:/example/x/worker.log", cwd="D:/example/root"))
    denied(hook("(cd /d/example/x && tail -f worker.log)", cwd="D:/example/root"), "worker.log")


def test_unresolved_directory_does_not_add_a_file_identity(hook, test_directory):
    cwd = test_directory.as_posix()
    path = f"{cwd}/worker.log"
    for _ in range(3):
        allowed(hook(tool="Read", path=path, cwd=cwd))
    allowed(hook("(cd $ROOT && cat worker.log)", cwd=cwd))
    state_dir = guard._temp_directory() / guard.DEFAULTS["state_directory"]
    state = guard._load(guard._state_path(state_dir, "lead-session"))
    counts = state["agents"][json.dumps(("session_id", "lead-session"))]
    assert counts == {guard._file_key(path, guard.DEFAULTS, cwd): 3}
    assert guard._file_key("worker.log", guard.DEFAULTS, "/unknown/mount") is None
    assert guard._shell_rules("(cd D:/example/one && cd D:/example/two && cat worker.log)", "Bash",
                              guard.DEFAULTS, cwd)[1] == set()
    assert guard._shell_rules("bash -c 'cd D:/example/one && cat worker.log'", "Bash",
                              guard.DEFAULTS, cwd)[1] == set()


def test_handoff_rejects_multiline_and_non_path_values(hook, test_directory, monkeypatch):
    cfg = test_directory / "registration.toml"
    reg = test_directory / "leads.json"
    cfg.write_text(f'handoff_registration = {json.dumps(str(reg))}\n', encoding="utf-8")
    reg.write_text(json.dumps({"cognia": {"handoff": "note\\nsecond line"}}), encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_PATH", cfg)
    notice, _ = hook("echo x", transcript_path=transcript(test_directory, 180_000))
    assert "note" not in notice["additionalContext"]
    assert "registered location" in notice["additionalContext"]


@pytest.mark.parametrize("registration", [None, "{broken", [], {"cognia": {}},
                                          {"cognia": {"handoff": "relative/note.md"}},
                                          {"cognia": {"handoff": "/invented/note.md"}},
                                          {"cognia": {"handoff": "D:/example/no|te.md"}},
                                          {"cognia": {"handoff": "D:/example/note.md\u2028second"}},
                                          {"cognia": {"handoff": "D:/example/note.md\nsecond"}}])
def test_handoff_invalid_registration_uses_general_wording(test_directory, registration):
    path = test_directory / "registration.json"
    if registration is None:
        path.unlink(missing_ok=True)
    elif isinstance(registration, str):
        path.write_text(registration, encoding="utf-8")
    else:
        path.write_text(json.dumps(registration), encoding="utf-8")
    text = guard._handoff_text({"handoff_registration": str(path), "handoff_key": "cognia.handoff"})
    assert "registered location" in text


def test_non_string_cwd_does_not_break_leading_directory_rule(hook):
    result = hook("cd sample", cwd=7)
    denied(result, "no leading")
    assert not result[1]


def test_notice_csv_omits_rows_after_suppression(hook, test_directory, monkeypatch):
    csv = test_directory / "context.csv"
    cfg = test_directory / "logging.toml"
    cfg.write_text(f'context_notice_tokens = 10\ncontext_log = {json.dumps(str(csv))}\n', encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_PATH", cfg)
    above = transcript(test_directory, 12, "above.jsonl")
    below = transcript(test_directory, 5, "below.jsonl")
    hook(event="UserPromptSubmit", transcript_path=above)
    hook(event="UserPromptSubmit", transcript_path=below)
    rows = csv.read_text(encoding="utf-8").splitlines()
    assert len(rows) == 1 and rows[0].endswith(",12")


def test_precompact_resets_notice_without_reading_transcript(hook, test_directory, monkeypatch):
    usage = transcript(test_directory, 180_000)
    first, _ = hook(event="UserPromptSubmit", transcript_path=usage)
    assert "additionalContext" in first
    original = guard._context_tokens

    def should_not_read(*args):
        raise AssertionError("PreCompact read the transcript")

    monkeypatch.setattr(guard, "_context_tokens", should_not_read)
    assert hook(event="PreCompact") == ({}, [])
    monkeypatch.setattr(guard, "_context_tokens", original)
    again, _ = hook("echo after compact", transcript_path=usage)
    assert "additionalContext" in again


def test_transcript_sampling_happens_without_state_lock(hook, test_directory, monkeypatch):
    directory = test_directory / guard.DEFAULTS["state_directory"]
    original = guard._context_tokens
    observed = []

    def probe(path, tail_bytes):
        with guard._state_lock(directory) as acquired:
            observed.append(acquired)
        return original(path, tail_bytes)

    monkeypatch.setattr(guard, "_context_tokens", probe)
    allowed(hook("echo lock probe", transcript_path=transcript(test_directory, 1)))
    assert observed == [True]


def test_handoff_registration_is_read_without_state_lock(hook, test_directory, monkeypatch):
    directory = test_directory / guard.DEFAULTS["state_directory"]
    registration = test_directory / "handoff.json"
    registration.write_text(json.dumps({"cognia": {"handoff": "D:/example/note.md"}}), encoding="utf-8")
    cfg = test_directory / "handoff.toml"
    cfg.write_text(f'context_notice_tokens = 10\nhandoff_registration = {json.dumps(str(registration))}\n',
                   encoding="utf-8")
    monkeypatch.setattr(guard, "CONFIG_PATH", cfg)
    acquired = []
    real_open = open

    def probe_open(path, *args, **kwargs):
        if str(path) == str(registration):
            with guard._state_lock(directory) as locked:
                acquired.append(locked)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", probe_open)
    notice, _ = hook("echo context", transcript_path=transcript(test_directory, 12))
    assert "D:/example/note.md" in notice["additionalContext"]
    assert acquired == [True]



@pytest.mark.parametrize("command", [
    "Set-Location D:/example/other; Get-Content -Tail 5 build.log",
    "sl D:/example/other; Get-Content build.log",
    "chdir D:/example/other; gc build.log",
    "Push-Location -Path D:/example/other; Get-Content build.log",
    "pushd D:/example/other\ntype build.log",
    "Pop-Location; Get-Content build.log",
    "popd; Get-Content build.log",
    'pwsh -Command "Set-Location D:/example/other; Get-Content build.log"',
    "cd D:/example/other; Get-Content build.log",
    "$null = cd D:/example/other; Get-Content build.log",
    'pwsh -Command "$null = cd D:/example/other; gc build.log"',
])
def test_relative_read_after_powershell_move_is_not_charged_to_hook_directory(hook, command):
    for _ in range(3):
        allowed(hook(tool="Read", path="build.log"))
    allowed(hook(command, tool="PowerShell"))


@pytest.mark.parametrize("command", [
    "Set-Location D:/example/other; Get-Content D:/example/build.log",
    "Get-Content build.log; Set-Location D:/example/other",
    'pwsh -Command "sl D:/example/other; gc D:/example/build.log"',
    "cd D:/example/other; Get-Content D:/example/build.log",
])
def test_known_file_beside_powershell_move_is_still_refused(hook, command):
    for _ in range(3):
        allowed(hook(tool="Read", path="build.log"))
    denied(hook(command, tool="PowerShell"), "d:/example/build.log")


def test_powershell_scoped_leading_directory_is_still_resolved(hook):
    for _ in range(3):
        allowed(hook(tool="Read", path="other/build.log"))
    denied(hook("cd D:/example/other && Get-Content build.log", tool="PowerShell"),
           "d:/example/other/build.log")


def test_powershell_move_names_do_not_widen_the_bash_leading_directory_rule(hook):
    for name in ("set-location", "sl", "chdir", "push-location", "pushd", "popd"):
        allowed(hook(f"{name} somewhere"))
    denied(hook("cd somewhere"), "no leading `cd`")


@pytest.mark.parametrize("command", [
    "sed -i 's/old/new/' notes.txt",
    "sed -i.bak 's/old/new/' notes.txt",
    "sed -Ei 's/old/new/' notes.txt",
    "sed --in-place 's/old/new/' notes.txt",
    "sed --in-place=.bak -e 's/old/new/' notes.txt",
    "sed -e 's/old/new/' notes.txt -i",
])
def test_in_place_sed_is_an_edit_not_a_look(hook, command):
    for _ in range(4):
        allowed(hook(command))


def test_looks_are_still_refused_around_in_place_sed(hook):
    for _ in range(3):
        allowed(hook("sed -n '1p' notes.txt"))
    allowed(hook("sed -i 's/old/new/' notes.txt"))
    denied(hook("sed -i 's/old/new/' other.txt && tail notes.txt"), "notes.txt")


@pytest.mark.parametrize("command", [
    "sed -ei notes.txt",
    "sed -e -i notes.txt",
    "sed -f -i notes.txt",
    "sed -n p -- -i notes.txt",
    "sed --expression -i notes.txt",
])
def test_sed_option_values_that_look_like_in_place_are_still_counted(hook, command):
    for _ in range(3):
        allowed(hook(tool="Read", path="notes.txt"))
    denied(hook(command), "notes.txt")


class _CopyCounter(str):
    copied = 0

    def __getitem__(self, key):
        part = super().__getitem__(key)
        if isinstance(key, slice):
            self.copied += len(part)
        return part


@pytest.mark.parametrize("unit,powershell", [
    ("a `\n", True), ("a \\\n", False), ("a `;", True), ("a \\;", False),
    ("@'\nx\n'@\n", True),
])
def test_lexer_copies_text_in_proportion_to_command_length(unit, powershell):
    source = _CopyCounter(unit * 500)
    guard._tokens(source, powershell)
    assert source.copied <= 2 * len(source)


@pytest.mark.parametrize("command,tool", [
    ("tail \\\n-n 5 \\\r\nworker.log", "Bash"),
    ("Get-Content `\n-Tail 5 `\r\nworker.log", "PowerShell"),
])
def test_continued_command_is_still_refused(hook, command, tool):
    for _ in range(3):
        allowed(hook(tool="Read", path="worker.log"))
    denied(hook(command, tool=tool), "worker.log")
