"""Claude Code's local context and repeated-read guard (Python 3.11+, stdlib only)."""

import json
import ntpath
import os
import re
import shlex
import sys
import time
from contextlib import contextmanager
from pathlib import Path

CONFIG_PATH = Path(__file__).with_name("guard.toml")
DEFAULTS = {
    "agent_fields": ["agent_id", "agent_type", "session_id"],
    "context_notice_tokens": 90_000,
    "transcript_tail_bytes": 400_000,
    "poll_limit": 3,
    "state_directory": "cc-guard-v2",
    "state_file_cap": 128,
    "shell_tools": ["Bash", "PowerShell"],
    "powershell_tools": ["PowerShell"],
    "read_tools": ["Read"],
    "leading_directory_tools": ["Bash"],
    "directory_commands": ["cd"],
    "powershell_directory_commands": ["set-location", "cd", "sl", "chdir", "push-location", "pushd",
                                      "pop-location", "popd"],
    "look_commands": ["tail", "cat", "head", "less", "get-content", "gc", "type", "grep", "rg", "sed", "waitfor.py"],
    "pattern_commands": ["grep", "rg", "sed"],
    "pattern_options": ["-e", "-f", "--regexp", "--file", "--expression"],
    "value_options": {
        "head": ["-n", "-c", "--lines", "--bytes"],
        "tail": ["-n", "-c", "--lines", "--bytes", "-s", "--sleep-interval", "--pid", "--max-unchanged-stats"],
        "grep": ["-A", "-B", "-C", "--after-context", "--before-context", "--context",
                 "--include", "--exclude", "--exclude-dir", "--exclude-from", "-m", "--max-count"],
        "rg": ["-A", "-B", "-C", "--after-context", "--before-context", "--context",
               "--glob", "-g", "--type", "--type-not", "-t", "-T", "-m", "--max-count"],
        "get-content": ["-Filter", "-TotalCount", "-Tail", "-Encoding", "-Delimiter",
                        "-ReadCount", "-Include", "-Exclude"],
        "waitfor.py": ["--interval", "--timeout"],
    },
    "look_aliases": {"gc": "get-content", "type": "get-content"},
    "single_path_commands": ["waitfor.py"],
    "in_place_options": {"sed": ["-i", "--in-place"]},
    "bash_wrappers": ["bash", "sh"],
    "powershell_wrappers": ["pwsh", "powershell"],
    "command_wrappers": {
        "env": ["-u", "--unset", "-C", "--chdir"],
        "nohup": [],
        "sudo": ["-u", "--user", "-g", "--group", "-h", "--host", "-p", "--prompt", "-C", "--close-from"],
        "timeout": ["-s", "--signal", "-k", "--kill-after"],
        "python": ["-X", "-W"],
        "python3": ["-X", "-W"],
        "py": ["-X", "-W"],
        "time": [], "nice": ["-n"], "xargs": ["-n", "-I"], "command": [],
    },
    "duration_wrappers": ["timeout"],
    "script_wrappers": ["python", "python3", "py"],
    "path_options": ["-Path", "-LiteralPath"],
    "log_extensions": ["log", "output", "out", "txt"],
    "handoff_registration": "",
    "handoff_key": "cognia.handoff",
    "wait_tool": "waitfor.py FILE MARKER",
    "wait_tool_location": "",
    "context_log": "",
}


def _config():
    try:
        with CONFIG_PATH.open("rb") as source:
            import tomllib

            overrides = tomllib.load(source)
        for key, value in overrides.items():
            default = DEFAULTS[key]
            if type(value) is not type(default):
                raise ValueError(key)
            if isinstance(value, int) and value < 1:
                raise ValueError(key)
            if isinstance(value, list) and (
                not value or any(not isinstance(item, str) or not item.strip() for item in value)
            ):
                raise ValueError(key)
            if isinstance(value, str) and default and not value.strip():
                raise ValueError(key)
            if isinstance(value, dict):
                for item in value.values():
                    if key == "look_aliases":
                        if not isinstance(item, str) or not item.strip():
                            raise ValueError(key)
                    elif not isinstance(item, list) or any(
                        not isinstance(option, str) or not option.strip() for option in item
                    ):
                        raise ValueError(key)
        return DEFAULTS | overrides, None
    except (OSError, ValueError, KeyError):
        return DEFAULTS, "guard: guard.toml unavailable or invalid; using built-in defaults."


@contextmanager
def _state_lock(directory):
    import errno

    directory.mkdir(parents=True, exist_ok=True)
    # One lock serializes state replacement and the directory-wide file cap.
    deadline = time.monotonic() + 0.190
    with (directory / ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt

            lock.seek(0)
            acquire = msvcrt.locking
            arguments = (lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            acquire = fcntl.flock
            arguments = (lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                acquire(*arguments)
                break
            except OSError as error:
                if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield False
                    return
                time.sleep(min(0.010, remaining))
                if time.monotonic() >= deadline:
                    yield False
                    return
        yield True


def _state_path(directory, session):
    return directory / f"session-{_digest(session)}.json"


def _temp_directory():
    # Follow tempfile's environment precedence without its per-process write probe.
    for variable in ("TMPDIR", "TEMP", "TMP"):
        candidate = os.environ.get(variable)
        if (candidate and os.path.isabs(candidate) and os.path.isdir(candidate)
                and os.access(candidate, os.W_OK)):
            return Path(candidate)
    import tempfile

    return Path(tempfile.gettempdir())


def _load(path):
    try:
        with path.open(encoding="utf-8") as source:
            state = json.load(source)
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict):
        raise ValueError("invalid session state")
    return state


def _save(path, state, temporary):
    try:
        with temporary.open("w", encoding="utf-8") as target:
            json.dump(state, target)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _prune(current, cap):
    with os.scandir(current.parent) as entries:
        others = [entry for entry in entries if entry.name.startswith("session-")
                  and entry.name.endswith(".json") and entry.name != current.name]
    keep = cap - int(current.exists())
    if len(others) > keep:
        others.sort(key=lambda entry: (entry.stat().st_mtime_ns, entry.name), reverse=True)
        for entry in others[keep:]:
            os.unlink(entry.path)


def _context_tokens(transcript, tail_bytes):
    # Preserve the original estimate from the last usage record in the transcript tail.
    try:
        with open(transcript, "rb") as source:
            source.seek(0, os.SEEK_END)
            source.seek(max(0, source.tell() - tail_bytes))
            lines = source.read(tail_bytes).decode("utf-8", "ignore").splitlines()
    except OSError:
        return 0
    for line in reversed(lines):
        if '"usage"' not in line:
            continue
        try:
            usage = json.loads(line)["message"]["usage"]
            if not isinstance(usage, dict):
                continue
            return sum(usage.get(key, 0) or 0 for key in
                       ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        except (ValueError, KeyError, TypeError):
            continue
    return 0


BASH_WORD = re.compile(r"""(?:'[^']*'|"(?:\\[\s\S]|[^"\\])*"|\\[\s\S]|[^\s'"\\;&|()<>\x60$]|\$(?!\())+""")
PS_WORD = re.compile(r"""(?:'(?:''|[^'])*'|"(?:\x60[\s\S]|[^"\x60])*"|\x60[\s\S]|[^\s'"\x60;&|()<>$]|\$(?!\())+""")
OPERATOR = re.compile(r"[0-9]*(?:<<<|<<-|<<|>>|<>|>&|<&|>\||>|<)|&>>|&>|&&|\|\||\|&|[;&|()]")
REDIRECT = re.compile(r"[0-9]*[<>]|&>")
CONNECTORS = {"&&", "||", "|", "|&"}
# Compiled so the lexer can match at an offset without copying the rest of the command.
CONTINUATION = re.compile(r".\r?\n")
HERE_STRING_OPENER = re.compile(r"@['\"]\r?\n")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=")
BASH_COMPOUND = {
    "if", "then", "elif", "else", "fi", "for", "select", "case", "esac",
    "while", "until", "do", "done", "function", "{", "}", "!",
}


class Token:
    __slots__ = ("kind", "value", "body")

    def __init__(self, kind, value):
        self.kind = kind
        self.value = value
        self.body = None

class Command:
    __slots__ = ("words", "input_paths", "depth")

    def __init__(self, words, input_paths, depth):
        self.words = words
        self.input_paths = input_paths
        self.depth = depth


def _word(raw, powershell):
    if not any(escape in raw for escape in ("'", '"', "`" if powershell else "\\")):
        return raw
    if powershell:
        # Translate PowerShell's literal quotes and backtick escapes into shlex words.
        fragments = re.findall(r"""'(?:''|[^'])*'|"(?:\x60[\s\S]|[^"\x60])*"|\x60[\s\S]|[^'"`]+""", raw)
        literal = []
        for part in fragments:
            if part.startswith("'"):
                literal.append(part[1:-1].replace("''", "'"))
            elif part.startswith('"'):
                literal.append(re.sub(r"\x60([\s\S])", r"\1", part[1:-1]))
            elif part.startswith(chr(96)):
                literal.append(part[1:])
            else:
                literal.append(part)
        raw = shlex.quote("".join(literal))
    # POSIX shlex does not remove escaped newlines on its own.
    else:
        raw = re.sub(r"""'[^']*'|\\(?:\r?\n|[\s\S])""",
                     lambda match: "" if match[0] in ("\\\n", "\\\r\n") else match[0], raw)
    words = shlex.split(raw)
    return words[0] if len(words) == 1 else ""


def _tokens(source, powershell):
    pattern = PS_WORD if powershell else BASH_WORD
    tokens = []
    heredocs = []
    expecting_delimiter = None
    position = 0
    while position < len(source):
        char = source[position]
        if char in " \t\r":
            position += 1
            continue
        if char == (chr(96) if powershell else "\\"):
            continuation = CONTINUATION.match(source, position)
            if continuation:
                position = continuation.end()
                continue
        if char == "#":
            end = source.find("\n", position)
            position = len(source) if end < 0 else end
            continue
        if char == "\n":
            if expecting_delimiter is not None:
                raise ValueError("missing here-document delimiter")
            tokens.append(Token("operator", "\n"))
            position += 1
            for delimiter, strip_tabs in heredocs:
                body_start = position
                while position < len(source):
                    end = source.find("\n", position)
                    next_line = len(source) if end < 0 else end + 1
                    line = source[position:next_line].removesuffix("\n").removesuffix("\r")
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter.value:
                        delimiter.body = source[body_start:position]
                        position = next_line
                        break
                    position = next_line
                else:
                    raise ValueError("unterminated here-document")
            heredocs.clear()
            continue
        if powershell and source[position:position + 2] in ("@'", '@"'):
            quote = source[position + 1]
            start = HERE_STRING_OPENER.match(source, position)
            if not start:
                raise ValueError("invalid PowerShell here-string opener")
            position = start.end()
            end = re.compile(r"^" + quote + "@", re.MULTILINE).search(source, position)
            if not end:
                raise ValueError("unterminated PowerShell here-string")
            tokens.append(Token("literal", source[position:end.start()]))
            position = end.end()
            continue
        operator = OPERATOR.match(source, position)
        if operator:
            if expecting_delimiter is not None:
                raise ValueError("missing here-document delimiter")
            value = operator[0]
            tokens.append(Token("operator", value))
            if not powershell and value.lstrip("0123456789") in {"<<", "<<-"}:
                expecting_delimiter = value.endswith("-")
            position = operator.end()
            continue
        match = pattern.match(source, position)
        if not match:
            raise ValueError("unsupported or incomplete shell word")
        raw = match[0]
        kind = "word"
        if not powershell and ASSIGNMENT.match(raw):
            kind = "assignment"
        elif (not powershell and raw in BASH_COMPOUND) or (powershell and raw in {"{", "}"}):
            kind = "compound"
        token = Token(kind, _word(raw, powershell))
        if expecting_delimiter is not None:
            heredocs.append((token, expecting_delimiter))
            expecting_delimiter = None
        tokens.append(token)
        position = match.end()
    if heredocs or expecting_delimiter is not None:
        raise ValueError("missing here-document body")
    return tokens


def _parse(tokens, powershell):
    commands = []
    words = []
    current = []
    depth = 0
    input_paths = []
    redirect = None
    awaiting_command = False
    closed_group = False
    invoked = False

    def finish():
        nonlocal words, current, invoked, input_paths
        if redirect or invoked and not words:
            raise ValueError("missing shell operand")
        if current:
            commands.append(Command(words, input_paths, depth))
        words, current, invoked, input_paths = [], [], False, []

    for token in tokens:
        value = token.value
        if token.kind != "operator":
            if closed_group and not redirect:
                raise ValueError("unexpected word after subshell")
            current.append(token)
            if not redirect and (words or token.kind != "assignment"):
                if not words and token.kind == "compound":
                    raise ValueError("unsupported shell compound command")
                words.append(value if token.kind != "literal" else "")
            if redirect and redirect.lstrip("0123456789") == "<":
                input_paths.append(value)
            redirect = None
            awaiting_command = False
        elif REDIRECT.match(value):
            if redirect:
                raise ValueError("missing redirection operand")
            current.append(token)
            redirect = value
        elif value == "(":
            if current or closed_group:
                raise ValueError("unsupported shell grouping")
            depth += 1
            awaiting_command = True
        elif value == ")":
            if not depth or awaiting_command:
                raise ValueError("unexpected closing parenthesis")
            finish()
            depth -= 1
            closed_group = True
        elif powershell and value == "&" and not current and not closed_group:
            invoked = True
        else:
            if value in CONNECTORS and not (current or closed_group):
                raise ValueError("missing command before operator")
            if awaiting_command and value != "\n":
                raise ValueError("missing command after operator")
            finish()
            closed_group = False
            if value in CONNECTORS:
                awaiting_command = True
    if depth or awaiting_command:
        raise ValueError("incomplete shell command")
    finish()
    return commands


def _absolute_path(path, base=None):
    """Resolve only complete Windows paths and literal children of those paths."""
    if (not isinstance(path, str) or not path or any(c in path for c in "$*?[`{}\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029\x00")
            or path == "-" or path.startswith("~")):
        return None
    raw = path
    drive_mount = re.fullmatch(r"/([A-Za-z])(?:/(.*))?", raw)
    if drive_mount:
        raw = drive_mount.group(1) + ":/" + (drive_mount.group(2) or "")
    if re.match(r"^[A-Za-z]:[\\/]", raw):
        return ntpath.normcase(ntpath.normpath(raw)).replace("\\", "/")
    if raw.startswith("\\\\"):
        tail = raw[2:].replace("\\", "/").split("/")
        if len(tail) < 2 or not tail[0] or not tail[1]:
            return None
        return ntpath.normcase(ntpath.normpath(raw)).replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        return None
    resolved_base = _absolute_path(base) if base is not None else None
    if resolved_base is None:
        return None
    return ntpath.normcase(ntpath.normpath(ntpath.join(resolved_base, raw))).replace("\\", "/")


def _file_key(path, config, cwd=None):
    normalized = _absolute_path(path, cwd)
    if normalized is None:
        return None
    name = normalized.rsplit("/", 1)[-1]
    if "\n" not in name and "\r" not in name and any(
        name.endswith("." + extension.lower()) for extension in config["log_extensions"]
    ):
        return "file:" + normalized
    return None


def _basename(word):
    return word.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")


def _unwrap(words, config, powershell):
    if powershell and len(words) >= 3 and words[0].startswith("$") and words[1] == "=":
        words = words[2:]
    while words and (wrapper := _basename(words[0])) in config["command_wrappers"]:
        if wrapper == "env" and any(option == "-C" or option.startswith("-C")
                                     or option.startswith("--chdir") for option in words[1:]):
            return []
        value_options = config["command_wrappers"][wrapper]
        end = 1
        while end < len(words) and words[end].startswith("-"):
            option = words[end]
            end += 1
            if option == "--":
                break
            if wrapper in config["script_wrappers"] and option in {"-c", "-m"}:
                return []
            if option in value_options:
                end += 1
        while end < len(words) and ASSIGNMENT.match(words[end]):
            end += 1
        if wrapper in config["duration_wrappers"]:
            end += 1
        words = words[end:]
        if wrapper in config["script_wrappers"]:
            return words if words and _basename(words[0]) in config["single_path_commands"] else []
    return words


def _look_paths(command, arguments, config, powershell):
    pattern_command = command in config["pattern_commands"]
    value_options = config["value_options"].get(config["look_aliases"].get(command, command), [])
    path_options = config["path_options"]
    pattern_options = config["pattern_options"] if pattern_command else []
    pattern_file_options = {"-f", "--file"} if pattern_command else set()
    if powershell and command in {"get-content", "gc", "type"}:
        value_options = [option.casefold() for option in value_options]
        path_options = [option.casefold() for option in path_options]
    positional = []
    paths = []
    has_pattern_option = False
    options = True
    pending_option = None
    for argument in arguments:
        if pending_option:
            if pending_option in path_options or pending_option in pattern_file_options:
                paths.append(argument)
            pending_option = None
        elif options and argument == "--":
            options = False
        elif options and argument.startswith("-") and argument != "-":
            option, equals, value = argument, "", ""
            if powershell and command in {"get-content", "gc", "type"}:
                if not equals or ":" in option:
                    option, equals, value = argument.partition(":")
                option = option.casefold()
            if not powershell and len(option) > 2 and not option.startswith("--") and option[:2] in pattern_options:
                option, equals, value = option[:2], "=", option[2:]
            elif not equals:
                option, equals, value = argument.partition("=")
            if option in pattern_options:
                has_pattern_option = True
            if option in path_options and equals:
                paths.append(value)
            if option in pattern_file_options and equals:
                paths.append(value)
            if not equals and option in path_options + value_options + pattern_options:
                pending_option = option
            elif not equals and len(option) > 2 and option[:2] in pattern_file_options:
                paths.append(option[2:])
                if option[:2] in pattern_options:
                    has_pattern_option = True
        else:
            positional.append(argument)
    if pattern_command and not has_pattern_option:
        positional = positional[1:]
    return paths + positional


def _edits_in_place(command, arguments, config):
    """Whether an option (not an option's value) makes this command rewrite its operands."""
    flags = config["in_place_options"].get(command)
    if not flags:
        return False
    takes_value = config["value_options"].get(command, []) + (
        config["pattern_options"] if command in config["pattern_commands"] else [])
    pending = False
    for argument in arguments:
        if pending:
            pending = False
        elif argument == "--":
            break
        elif argument.startswith("--"):
            name, equals, _ = argument.partition("=")
            if name in flags:
                return True
            pending = not equals and name in takes_value
        elif argument.startswith("-"):
            # A short cluster ends at the first letter that takes the rest as its value.
            for index, letter in enumerate(argument[1:], 1):
                if "-" + letter in flags:
                    return True
                if "-" + letter in takes_value:
                    pending = index == len(argument) - 1
                    break
    return False


def _command_paths(commands, config, powershell, depth=0, cwd=None):
    for part in commands:
        words = _unwrap(part.words, config, powershell)
        if not words:
            continue
        command, *arguments = words
        command = _basename(command)
        if powershell and command in config["powershell_directory_commands"]:
            cwd = None  # Later relative operands belong to a directory that is not tracked.
        for path in part.input_paths:
            yield path, cwd
        if command in config["look_commands"]:
            if (command not in config["single_path_commands"]
                    and not _edits_in_place(command, arguments, config)):
                for path in _look_paths(command, arguments, config, powershell):
                    yield path, cwd
            continue
        nested_powershell = command in config["powershell_wrappers"]
        if not nested_powershell and command not in config["bash_wrappers"]:
            continue
        for index, option in enumerate(arguments):
            if not option.startswith("-") or option in {"-", "--"}:
                break
            is_command = (option.lower() in {"-command", "-c"} if nested_powershell
                          else not option.startswith("--") and "c" in option[1:])
            if is_command:
                if index + 1 == len(arguments) or depth >= 16:
                    raise ValueError("missing or deeply nested shell command")
                nested = _tokens(arguments[index + 1], nested_powershell)
                nested_commands = _parse(nested, nested_powershell)
                if not any(part.words and _basename(part.words[0]) in config["directory_commands"]
                           for part in nested_commands):
                    yield from _command_paths(nested_commands, config, nested_powershell,
                                              depth + 1, cwd)
                break
            if nested_powershell and option.lower() in {"-file", "-f", "-encodedcommand", "-enc"}:
                break


def _digest(value):
    # The builtin SHA-256 implementation avoids loading OpenSSL on current Python.
    try:
        from _sha2 import sha256
    except ImportError:
        from hashlib import sha256

    return sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def _shell_rules(command, tool, config, cwd=None):
    if tool not in config["shell_tools"] or not command:
        return False, set()
    powershell = tool in config["powershell_tools"]
    try:
        tokens = _tokens(command, powershell)
        commands = _parse(tokens, powershell)
        leading_directory = bool(commands and commands[0].depth == 0 and commands[0].words
                                 and _basename(commands[0].words[0]) in config["directory_commands"])
        scope = re.fullmatch(
            r"(?:\()?cd ((?:[A-Za-z]:[\\/]|/[A-Za-z]/)[^\s<>:\"|?*`$;()]+) && (.+?)(?:\))?",
            command, re.DOTALL,
        )
        if scope and (not command.startswith("(") or command.endswith(")")):
            rest = scope.group(2)
            if any(char in rest for char in "\"'$`;&<>()") or re.search(r"(?:^|[|\s])cd(?:\s|$)", rest):
                scope = None
        else:
            scope = None
        shell_directory = _absolute_path(cwd)
        scoped = bool(scope)
        directory_parts = [part for part in commands
                           if part.words and _basename(part.words[0]) in config["directory_commands"]]
        if scoped:
            shell_directory = _absolute_path(scope.group(1), shell_directory)
        if scoped and shell_directory is None: return leading_directory, set()
        if directory_parts and not scoped:
            shell_directory = None
        # A scoped `cd DIR &&` is resolved above; it is not a later move to an unknown directory.
        remaining = commands[1:] if scoped else commands
        keys = {key for path, directory in _command_paths(remaining, config, powershell, cwd=shell_directory)
                if (key := _file_key(path, config, directory))}
    except ValueError:
        return False, set()
    return leading_directory, keys


def _handoff_text(config):
    registration = config.get("handoff_registration", "")
    key = config.get("handoff_key", "cognia.handoff")
    try:
        with open(registration, encoding="utf-8") as source:
            value = json.load(source)
        for component in key.split("."):
            value = value[component]
        if (isinstance(value, str) and value and value == value.strip()
                and _absolute_path(value) is not None
                and all((not any(char in component for char in '<>:"|?*')
                         or index == 0 and re.fullmatch(r"[A-Za-z]:", component))
                        and not any(ord(char) < 32 for char in component)
                        for index, component in enumerate(re.split(r"[\\/]", value)))):
            return f"Write the private handoff at {value}; give the owner one resume line."
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "Write the private handoff using its registered location; give the owner one resume line."


def _decision(event, config, state, agent, tokens, handoff):
    name = event["hook_event_name"]
    output = {"hookEventName": name}
    threshold = config["context_notice_tokens"]
    if (tokens >= threshold and not event.get("agent_id") and not state.get("noticed_lead")):
        output["additionalContext"] = (
            f"CONTEXT {tokens:,} tokens >= {threshold:,}: finish this step, {handoff}"
        )
        state["noticed_lead"] = True
    if name == "UserPromptSubmit":
        state.pop("agents", None)
        return output

    tool = event.get("tool_name")
    inputs = event.get("tool_input") or {}
    directory, keys = _shell_rules(
        str(inputs.get("command") or ""), tool, config, event.get("cwd"))
    reason = None
    if directory and tool in config["leading_directory_tools"]:
        reason = ("guard: no leading `cd` (it appends an environment block each time). "
                  "Use absolute paths, `git -C DIR`, or a subshell `(cd DIR && ...)`.")
    else:
        if tool in config["read_tools"]:
            key = _file_key(str(inputs.get("file_path") or ""), config, event.get("cwd"))
            if key:
                keys.add(key)
        if keys:
            counters = state.setdefault("agents", {}).setdefault(agent, {})
            limit = config["poll_limit"]
            hits = []
            for key in sorted(keys):
                counters[key] = counters.get(key, 0) + 1
                if counters[key] > limit:
                    hits.append(key)
            if hits:
                what = hits[0].split(":", 1)[1]
                location = config["wait_tool_location"]
                remedy = f"`{config['wait_tool']}`" + (f" ({location})" if location else "")
                reason = (f"guard: {what} already ran {limit}x this prompt. Wait with one background "
                          f"{remedy}, or end the turn and tell the owner.")
    if reason:
        output.update(permissionDecision="deny", permissionDecisionReason=reason)
    return output


def main():
    warnings = []
    output = None
    try:
        event = json.load(sys.stdin)
        event_name = event.get("hook_event_name")
        if event_name not in {"UserPromptSubmit", "PreToolUse", "PreCompact"}:
            return
        config, warning = _config()
        if warning:
            warnings.append(warning)
        session = str(event.get("session_id") or "")
        directory = _temp_directory() / config["state_directory"]
        agent = json.dumps(next(((field, event[field]) for field in config["agent_fields"] if event.get(field)),
                                ("session_id", session)))
        if event_name == "PreCompact":
            with _state_lock(directory) as locked:
                if not locked:
                    warnings.append("guard: state lock timed out; allowing tool use.")
                    return
                path = _state_path(directory, session)
                state = _load(path)
                state.pop("noticed_lead", None)
                if state or path.exists():
                    _save(path, state, directory / ".state.tmp")
            return
        with _state_lock(directory) as locked:
            if not locked:
                warnings.append("guard: state lock timed out; allowing tool use.")
                return
            path = _state_path(directory, session)
            state = _load(path)
            noticed = bool(state.get("noticed_lead"))
        # Transcript reads, registration reads and telemetry writes stay outside the lock.
        tokens = None if noticed else _context_tokens(
            event.get("transcript_path") or "", config["transcript_tail_bytes"])
        if tokens is not None and event["hook_event_name"] == "UserPromptSubmit" and config["context_log"]:
            try:
                with open(config["context_log"], "a", encoding="utf-8") as log:
                    log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')},{session[:8]},{tokens}\n")
            except OSError:
                pass
        handoff = (_handoff_text(config) if tokens is not None
                   and tokens >= config["context_notice_tokens"]
                   and not event.get("agent_id") and not noticed else None)
        with _state_lock(directory) as locked:
            if not locked:
                warnings.append("guard: state lock timed out; allowing tool use.")
                return
            # The directory lock gives all saves one staging path. A killed writer
            # leaves at most one incomplete save, which the next holder clears.
            temporary = directory / ".state.tmp"
            temporary.unlink(missing_ok=True)
            state = _load(path)
            output = _decision(event, config, state, agent, tokens or 0, handoff)
            if state or path.exists():
                _save(path, state, temporary)
            _prune(path, config["state_file_cap"])
    except Exception:
        output = None
        warnings.append("guard: internal hook error; allowing tool use.")
    finally:
        response = {}
        if output and len(output) > 1:
            response["hookSpecificOutput"] = output
        if warnings:
            response["systemMessage"] = " ".join(warnings)
        if response:
            sys.stdout.write(json.dumps(response))


if __name__ == "__main__":
    main()
