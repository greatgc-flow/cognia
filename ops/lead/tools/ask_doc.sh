#!/usr/bin/env bash
# ask_doc.sh NAME OUTDIR [PROFILE] [FALLBACK]: one writable design, plan, review or tooling ask.
# Query: _pkg/briefs/NAME.md. The peer may write only inside OUTDIR; it reads cognia, briefs, tools, plan.
# Extra required read dirs: ASK_DIRS (whitespace-separated) or ASK_DIRS_FILE (UTF-8, one directory per line).
# Place authorized external files in a narrow workspace directory first, then name that directory and use the staged paths in the brief.
# Reply: briefs/NAME.<profile>.out.md, put there only when the ask ended with exit 0 and a reply; log beside it.
# The last line is "NAME BY <profile>" or "NAME FAIL". When PROFILE fails, one other profile is asked (ASK_FALLBACK names both): FALLBACK or the first
# alternative of seat ASK_FALLBACK_SEAT that the live quota allows, never one of ASK_NOT (profiles of the other seats of a review).
W=${ASK_WORKSPACE:-{{WORKSPACE}}}; B=${ASK_BRIEFS:-$W/_pkg/briefs}; N=$1; O=$2; P=${3:-}; F=${4:-}
unset PEER_BASE_FILE
source "$(dirname -- "$0")/peer_route.sh" && source "$(dirname -- "$0")/peer_slot.sh" || exit 2
[[ -s $B/$N.md && -n $O ]] || { echo "USAGE ask_doc.sh NAME OUTDIR [PROFILE] [FALLBACK] (missing $B/$N.md)"; exit 2; }
base_query() {
  [[ -n ${PEER_BASE_FILE:-} && -f $PEER_BASE_FILE && -r $PEER_BASE_FILE && -s $PEER_BASE_FILE ]] ||
    { echo "PEER_BASE_FILE must name a readable, non-empty file" >&2; return 2; }
}
PEER_BASE_FILE=$(route_value PEER_BASE_FILE) || { echo "$PEER_BASE_FILE" >&2; exit 2; }
base_query || exit 2
# Resolve the manifest once, before quota routing, slot admission or fallback. Native
# Windows resolution follows junctions as well as symlinks and keeps drive paths usable by peers.
resolve_manifest() {
    MSYS2_ARG_CONV_EXCL='*' MSYS2_ENV_CONV_EXCL='ASK_DIRS;ASK_DIRS_FILE' \
      PYTHONIOENCODING=utf-8 python - "$W" "$B" "$O" "$N" <<'PY'
import os
from pathlib import Path
import re
import subprocess
import sys


def die(message):
    print(f"ERROR ask_doc.sh: {message}", file=sys.stderr)
    sys.exit(2)


def native_path(value):
    if os.name == "nt" and value.startswith("/") and not value.startswith("//"):
        value = subprocess.check_output(["cygpath", "-am", value], encoding="utf-8").rstrip("\r\n")
    return Path(value)


def contains(parent, child):
    return child == parent or parent in child.parents


def path_text(path):
    value = path.as_posix()
    if "\n" in value or "\r" in value:
        die(f"line breaks are unsupported in paths: {value!r}")
    return value


try:
    workspace_path = native_path(sys.argv[1])
    workspace = workspace_path.resolve(strict=True)
    workspace_spelling = Path(os.path.abspath(workspace_path))
    briefs = native_path(sys.argv[2]).resolve(strict=True)
    output = native_path(sys.argv[3]).resolve()
except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
    die(f"cannot resolve workspace, briefs or writable directory: {exc}")
if not workspace.is_dir() or not briefs.is_dir() or (output.exists() and not output.is_dir()):
    die("workspace, briefs and writable paths must be directories")
if os.environ.get("ASK_REVIEW_PASS") and (
    "/cognia/" in output.as_posix().lower() + "/" or contains(output, workspace)
):
    die(f"a reviewer writes outside the repository, not in {output.as_posix()}")


def allowed(root):
    return contains(workspace, root) and root != workspace and not contains(root, output)


def read_root(value, source):
    try:
        path = native_path(value)
        lexical = Path(os.path.abspath(path))
        if not any(contains(base, lexical) or contains(lexical, base) for base in (workspace, workspace_spelling)):
            die(f"{source} entry {value!r} is outside the workspace. Stage authorized named files in a narrow workspace directory and list that directory.")
        root = path.resolve(strict=True)
        if not root.is_dir() or not os.access(root, os.R_OK | os.X_OK):
            die(f"{source} entry {value!r} must name a readable directory")
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        die(f"cannot use {source} entry {value!r}: {exc}")
    if not contains(workspace, root) and not contains(root, workspace):
        die(f"{source} entry {value!r} resolves outside the workspace")
    if not allowed(root):
        suggestions = []
        if root != workspace and contains(workspace, root):
            try:
                for child in root.iterdir():
                    try:
                        candidate = child.resolve(strict=True)
                        if allowed(candidate) and candidate.is_dir() and os.access(candidate, os.R_OK | os.X_OK):
                            name = path_text(candidate)
                            if name not in suggestions:
                                suggestions.append(name)
                            if len(suggestions) == 3:
                                break
                    except (OSError, RuntimeError):
                        continue
            except OSError:
                pass
        hint = " Eligible subdirectories include " + ", ".join(repr(name) for name in suggestions) + "." if suggestions else ""
        die(f"{source} entry {value!r} equals or contains the workspace or writable directory. Pass specific workspace subdirectories that do not contain {path_text(output)!r}.{hint}")
    return root


repository = (workspace / "cognia").resolve()
targets_repository = output == repository and workspace in repository.parents and repository.is_dir()
defaults = [workspace / name for name in ("_pkg/briefs", "_pkg/tools", "_pkg/plan")]
# The writable repository target already grants access to itself.
if not targets_repository:
    defaults.insert(0, workspace / "cognia")
requested = [(path_text(path), "default read root") for path in defaults]
requested.append((path_text(briefs), "ASK_BRIEFS"))
requested.extend((value, "ASK_DIRS") for value in os.environ.get("ASK_DIRS", "").split())
list_file = os.environ.get("ASK_DIRS_FILE")
if list_file:
    try:
        with native_path(list_file).open(encoding="utf-8-sig") as entries:
            requested.extend((value, "ASK_DIRS_FILE") for line in entries if (value := line.rstrip("\r\n")).strip())
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        die(f"cannot read ASK_DIRS_FILE {list_file!r}: {exc}")
roots = dict.fromkeys(read_root(value, source) for value, source in requested)

# Scan the original brief for advisory mentions only. Shell expansions and URI
# punctuation are excluded, and the workspace itself counts for this check.
prefix = r"[A-Za-z]:[/\\]|[/\\]{2}|/[A-Za-z]/" if os.name == "nt" else r"[A-Za-z]:[/\\]|/"
mention = re.compile(rf"(?<![\w/\\:$])(?P<quote>[`\"']?)(?P<path>{prefix})")
outside = set()
try:
    with (briefs / (sys.argv[4] + ".md")).open(encoding="utf-8-sig", errors="replace") as brief:
        for line in brief:
            end = 0
            for match in mention.finditer(line):
                if match.start() < end:
                    continue
                start = match.start("path")
                quote = match.group("quote")
                end = line.find(quote, match.end()) if quote else -1
                if end < 0:
                    end = start + re.match(r"[^\s`\"'<>|;,()]+", line[start:]).end()
                value = line[start:end]
                if not quote:
                    value = value.rstrip(".,:;!")
                if any(char in value for char in "$`*?{}"):
                    continue
                if os.name != "nt" and not value.startswith("/"):
                    outside.add(value)
                    continue
                if os.name == "nt" and re.match(r"^/[A-Za-z]/", value):
                    value = value[1] + ":" + value[2:]
                path = Path(os.path.abspath(value))
                if not any(contains(root, path) for root in (workspace, workspace_spelling, *roots)):
                    outside.add(path)
except (OSError, ValueError) as exc:
    die(f"cannot read the brief: {exc}")
if outside:
    print(f"WARNING ask_doc.sh: the prompt names {len(outside)} absolute path(s) outside the workspace and --add-dir roots", file=sys.stderr)
sys.stdout.reconfigure(newline="\n")
print("yes" if os.name == "nt" and targets_repository else "no")
for path in (workspace, briefs, output, *roots):
    print(path_text(path))
PY
}
manifest=$(resolve_manifest) || exit 2
mapfile -t paths <<< "$manifest"
windows_cognia=${paths[0]}; W=${paths[1]}; B=${paths[2]}; O=${paths[3]}
roots=("${paths[@]:4}"); dirs=()
for d in "${roots[@]}"; do dirs+=(--add-dir "$d"); done
[[ -n $P ]] || P=$(route_select document) || exit 2
mkdir -p "$O" || exit 2
own=$B/.ask-$N.pid; pid=$(cat "$own" 2> /dev/null) || pid=  # two runs of one name would share query, log and reply
if [[ -n $pid ]] && kill -0 "$pid" 2> /dev/null; then echo "ASK_BUSY $N: shell $pid still runs this ask" >&2; echo "$N FAIL"; exit 1; fi
echo $$ > "$own" || exit 2
Q="$B/$N.sent.md"; attempt=
write_query() {
    local peer=$1 scratch=$attempt
    scratch=${scratch//\\/\\\\}; scratch=${scratch//\"/\\\"}; scratch=${scratch//\$/\\\$}; scratch=${scratch//\`/\\\`}
    {
        if [[ ${ASK_REVIEW_PASS:-} ]]; then
            printf 'Start your reply with VERDICT: approve or VERDICT: changes, then SCORE: n/100. Approval requires %s/100. Use this format if the brief below names an older one.\n\n' "$ASK_REVIEW_PASS"
        fi
        base_rules_line "$W/cognia/ops/lead/workspace/AGENTS.md"; echo
        cat -- "$B/$N.md" || return 2
        printf '\nOutput folder for every file you write: `%s` (this exact path, not a temp folder).\n' "$O"
        printf '\nEffective read directories:\n\n```text\n'
        printf '%s\n' "${roots[@]}"
        printf '```\n\nUse `%s` for temporary files your test commands let you place explicitly.\n' "$attempt"
        if [[ $peer == cx && $windows_cognia == yes ]]; then
            printf '%s\n' 'Cognia’s `tests/conftest.py` first tries the default pytest temp directory. On `PermissionError` its `tmp_path_factory` fixture uses a unique directory under `.pytest_cache/` at the pytest root and attempts to remove it at exit.'
            printf '\nIn Bash, append the requested pytest node to the following command.\n\n```sh\npython -B -m pytest -p no:cacheprovider\n```\n'
        else
            printf '\nIn Bash, append the requested pytest node to the following command.\n\n```sh\npython -B -m pytest -p no:cacheprovider --basetemp "%s/pytest"\n```\n' "$scratch"
        fi
    } > "$Q"
}
clean_attempt() {
    local child=$attempt
    [[ -n $child ]] || return 0
    attempt=
    # rmtree on Windows removes nested junctions without walking their targets.
    if MSYS2_ARG_CONV_EXCL='*' python - "$child" <<'PY'
from pathlib import Path
import shutil
import stat
import sys

child = Path(sys.argv[1])
try:
    info = child.lstat()
except FileNotFoundError:
    sys.exit(0)
if not stat.S_ISDIR(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
    sys.exit(1)
try:
    shutil.rmtree(child)
except OSError:
    sys.exit(1)
PY
    then
        [[ ! -e $child && ! -L $child ]] && return 0
    fi
    printf 'ERROR ask_doc.sh: could not remove attempt scratch %s\n' "$child" >&2
    return 2
}
trap 'clean_attempt; slot_free; rm -f -- "$own"' EXIT
ask() {
    local rc=0 out=$B/$N.$1.out.md log=$B/$N.$1.log peer=${1%%.*} agents stream_id
    local query=() status=()
    base_query || return $?
    query=(--query-file "$PEER_BASE_FILE")
    if [[ $peer == cc ]]; then
      agents=$W/cognia/AGENTS.md
      [[ -f $agents && -r $agents && -s $agents ]] ||
        { echo "Cognia AGENTS.md is missing or empty" >&2; return 2; }
      query+=(--query-file "$agents")
    fi
    slot_take "$peer" "$N" || return $?
    rm -f -- "$out.part" && [[ ! -d $out ]] || return 2
    attempt=$(mktemp -d "${O%/}/.ask-tmp.XXXXXXXX") || return 2
    if [[ ! -d $attempt || -L $attempt ]] || ! mkdir -- "$attempt/probe" || ! rmdir -- "$attempt/probe"; then
        printf 'ERROR ask_doc.sh: cannot create and remove scratch inside %s\n' "$attempt" >&2
        return 2
    fi
    write_query "$peer" || return 2
    : > "$log" || return 2
    stream_id=$(python -B -c 'from uuid import uuid4; print(uuid4().hex)') || return 2
    # The manifest preflight already emits this advisory using the actual workspace
    # boundary. Keep other diagnostics and capture PeerHub's own exit status.
    # PeerHub allocates its own scratch from the inherited temp environment.
    peerhub ask "$peer" -p "$1" "${query[@]}" --query-file "$Q" --stream "$N-$stream_id" --fresh --class plan --timeout-seconds "${ASK_LIMIT:-3600}" --writable -w "$O" \
      "${dirs[@]}" --final-only --response-out "$out.part" 2>&1 |
        sed -E '/^[[:space:]]*([Ww][Aa][Rr][Nn]([Ii][Nn][Gg])?[:[:space:]]+[[:space:]]*)?the prompt names [0-9]+ absolute path.*outside the workspace and --add-dir roots/d' >> "$log"
    status=("${PIPESTATUS[@]}")
    if (( status[0] != 0 )); then printf 'PEER_EXIT=%s\n' "${status[0]}" >> "$log"; rc=1; fi
    if (( status[1] != 0 )); then rc=2; fi
    clean_attempt 2>> "$log" || { tail -n 1 -- "$log" >&2; rc=2; }
    slot_free
    if (( rc == 0 )) && [[ ! -f $out.part || ! -s $out.part ]]; then echo "Missing peer reply" >> "$log"; rc=1; fi
    if (( rc == 0 )); then mv -fT "$out.part" "$out" || rc=2; fi
    if (( rc != 0 )); then rm -f -- "$out.part" || rc=2; fi
    printf '\nEXIT=%s\n' "$rc" >> "$log"
    return "$rc"
}
rc=0; ask "$P" || rc=$?
if (( rc != 0 && rc != 2 && rc != 75 )); then
    F=$(route_select "${ASK_FALLBACK_SEAT:-review_fallback}" "$F" "$P" ${ASK_NOT:-}) || F=
    if [[ -n $F ]]; then echo "ASK_FALLBACK $N: $P failed (exit $rc, $B/$N.$P.log) -> $F" >&2; P=$F; rc=0; ask "$P" || rc=$?; fi
fi
if (( rc == 0 )); then echo "$N BY $P"; else echo "$N FAIL"; exit 1; fi
