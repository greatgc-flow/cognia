#!/usr/bin/env bash
# ask_doc.sh NAME OUTDIR [PROFILE] [FALLBACK]: one writable design, plan, review or tooling ask.
# Query: _pkg/briefs/NAME.md. The peer may write only inside OUTDIR; it reads cognia, briefs, tools, plan. Extra read dirs: env ASK_DIRS (space-separated).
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
[[ -n $P ]] || P=$(route_select document) || exit 2
norm_dir() {
    local p=${1//\\//}
    if [[ -d $p ]]; then
        p=$(cd -P -- "$p" && pwd -P) || return 1
    else
        local parent base
        parent=$(dirname -- "$p")
        base=$(basename -- "$p")
        if [[ -d $parent ]]; then
            parent=$(cd -P -- "$parent" && pwd -P) || return 1
            p="${parent%/}/$base"
        fi
    fi
    if command -v cygpath >/dev/null 2>&1; then
        p=$(cygpath -m "$p") || return 1
    fi
    p=${p//\\//}
    while [[ $p != "/" && $p != [A-Za-z]:/ && $p == */ ]]; do
        p=${p%/}
    done
    printf '%s' "$p" | tr '[:upper:]' '[:lower:]'
}
dir_eq_or_contains() {
    local cand=$1 target=$2
    [[ $cand == "$target" ]] && return 0
    if [[ $cand == */ ]]; then
        [[ $target == "$cand"* ]] && return 0
    else
        [[ $target == "$cand/"* ]] && return 0
    fi
    return 1
}
norm_w=$(norm_dir "$W") || { echo "ERROR ask_doc.sh: invalid workspace root $W" >&2; exit 2; }
norm_o=$(norm_dir "$O") || { echo "ERROR ask_doc.sh: invalid writable dir $O" >&2; exit 2; }
for d in ${ASK_DIRS:-}; do
    norm_d=$(norm_dir "$d") || { echo "ERROR ask_doc.sh: invalid ASK_DIRS entry '$d'" >&2; exit 2; }
    if dir_eq_or_contains "$norm_d" "$norm_w" || dir_eq_or_contains "$norm_d" "$norm_o"; then
        echo "ERROR ask_doc.sh: ASK_DIRS entry '$d' equals or contains workspace root ($W) or writable dir ($O); pass only specific subdirectories." >&2
        exit 2
    fi
done
if [[ ${ASK_REVIEW_PASS:-} && ( $norm_o/ == */cognia/* || $norm_w/ == "$norm_o"/* ) ]]; then echo "ERROR ask_doc.sh: a reviewer writes outside the repository, not in $O" >&2; exit 2; fi
mkdir -p "$O" || exit 2
own=$B/.ask-$N.pid; pid=$(cat "$own" 2> /dev/null) || pid=  # two runs of one name would share query, log and reply
if [[ -n $pid ]] && kill -0 "$pid" 2> /dev/null; then echo "ASK_BUSY $N: shell $pid still runs this ask" >&2; echo "$N FAIL"; exit 1; fi
echo $$ > "$own" || exit 2
# 2026-12-22: a peer took "your writable directory" for its temp folder, so the sent query always names the absolute output folder.
Q="$B/$N.sent.md"; {
  if [[ ${ASK_REVIEW_PASS:-} ]]; then
    printf 'Start your reply with VERDICT: approve or VERDICT: changes, then SCORE: n/100. Approval requires %s/100. Use this format if the brief below names an older one.\n\n' "$ASK_REVIEW_PASS"
  fi
  base_rules_line "$W/cognia/ops/lead/workspace/AGENTS.md"; echo
  cat "$B/$N.md" && printf '\nOutput folder for every file you write: `%s` (this exact path, not a temp folder).\n' "$(cygpath -m "$O" 2>/dev/null || printf %s "$O")"; } > "$Q" || exit 2
trap 'slot_free; rm -f "$own"' EXIT
ask() {
    local rc=0 out=$B/$N.$1.out.md log=$B/$N.$1.log dirs=() d peer=${1%%.*} agents
    local query=()
    base_query || return $?
    query=(--query-file "$PEER_BASE_FILE")
    if [[ $peer == cc ]]; then
      agents=$W/cognia/AGENTS.md
      [[ -f $agents && -r $agents && -s $agents ]] ||
        { echo "Cognia AGENTS.md is missing or empty" >&2; return 2; }
      query+=(--query-file "$agents")
    fi
    slot_take "$peer" "$N" || return $?
    for d in ${ASK_DIRS:-}; do dirs+=(--add-dir "$d"); done
    rm -rf "$out.part"; [[ ! -e $out.part && ! -d $out ]] || return 2
    peerhub ask "$peer" -p "$1" "${query[@]}" --query-file "$Q" --stream "$N-$(date +%H%M%S)" --fresh --class plan --timeout-seconds "${ASK_LIMIT:-3600}" --writable -w "$O" \
      --add-dir "$W/cognia" --add-dir "$B" --add-dir "$W/_pkg/tools" --add-dir "$W/_pkg/plan" "${dirs[@]}" --final-only --response-out "$out.part" > "$log" 2>&1 || { echo "PEER_EXIT=$?" >> "$log"; rc=1; }  # 2 and 75 are the local stops of slot_take
    slot_free
    if (( rc == 0 )) && [[ ! -f $out.part || ! -s $out.part ]]; then echo "Missing peer reply" >> "$log"; rc=1; fi
    if (( rc == 0 )); then mv -fT "$out.part" "$out" || rc=2; fi
    printf '\nEXIT=%s\n' "$rc" >> "$log"
    return "$rc"
}
rc=0; ask "$P" || rc=$?
if (( rc != 0 && rc != 2 && rc != 75 )); then
    F=$(route_select "${ASK_FALLBACK_SEAT:-review_fallback}" "$F" "$P" ${ASK_NOT:-}) || F=
    if [[ -n $F ]]; then echo "ASK_FALLBACK $N: $P failed (exit $rc, $B/$N.$P.log) -> $F" >&2; P=$F; rc=0; ask "$P" || rc=$?; fi
fi
if (( rc == 0 )); then echo "$N BY $P"; else echo "$N FAIL"; exit 1; fi
