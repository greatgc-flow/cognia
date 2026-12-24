#!/usr/bin/env bash
# ask_doc.sh NAME OUTDIR [PROFILE] [FALLBACK] (2026-12-21, replaces per-task audit_*.sh copies): one writable design/plan/tooling ask.
# Query: _pkg/briefs/NAME.md. The peer may write only inside OUTDIR; it reads cognia, briefs, tools, plan. Reply: briefs/NAME.<profile>.out.md. Extra read dirs: env ASK_DIRS (space-separated).
# Prints "NAME BY <profile>" or "NAME FAIL". Falls back once to FALLBACK (from lane.conf by default) when PROFILE fails.
W=${ASK_WORKSPACE:-{{WORKSPACE}}}; B=${ASK_BRIEFS:-$W/_pkg/briefs}; N=$1; O=$2; P=${3:-}; F=${4:-}
source "$(dirname -- "$0")/peer_route.sh" || exit 2
if [[ ! $P ]]; then P=$(route_value SEAT_DOCUMENT) || { echo "$P"; exit 2; }; fi
if [[ ! $F ]]; then F=$(route_value SEAT_REVIEW_FALLBACK) || { echo "$F"; exit 2; }; fi
[[ -s $B/$N.md && -n $O ]] || { echo "USAGE ask_doc.sh NAME OUTDIR [PROFILE] [FALLBACK] (missing $B/$N.md)"; exit 2; }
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
mkdir -p "$O"
# 2026-12-22: a peer took "your writable directory" for its temp folder, so the sent query always names the absolute output folder.
Q="$B/$N.sent.md"; {
  if [[ ${ASK_REVIEW_PASS:-} ]]; then
    printf 'Start your reply with VERDICT: approve or VERDICT: changes, then SCORE: n/100. Approval requires %s/100. Use this format if the brief below names an older one.\n\n' "$ASK_REVIEW_PASS"
  fi
  cat "$B/$N.md"; printf '\nOutput folder for every file you write: `%s` (this exact path, not a temp folder).\n' "$(cygpath -m "$O" 2>/dev/null || printf %s "$O")"; } > "$Q"
# cc asks share ASK_CC_SLOTS slots across all ask_doc runs (default 3, owner 2026-12-22 "cc in parallel"; 1 = the old one-at-a-time rule); ASK_CC_NOT_BEFORE holds only cc asks until that time.
L=
. "$(dirname -- "$0")/peer_slot.sh"
cc_wait() {
    local s=0 i d; [[ -n ${ASK_CC_NOT_BEFORE:-} ]] && s=$(( $(date -d "$ASK_CC_NOT_BEFORE" +%s) - $(date +%s) )); if (( s > 0 )); then echo "ASK_WAIT $N: cc starts at $ASK_CC_NOT_BEFORE. Update the configured start time to change it." >&2; sleep "$s"; fi
    while :; do
        for ((i=1; i<=${ASK_CC_SLOTS:-3}; i++)); do
            d="$B/.ask_cc.lock"; (( i > 1 )) && d+=".$i"
            if mkdir "$d" 2>/dev/null; then L=$d; echo $$ > "$L/pid"; trap 'rm -rf "$L"' EXIT; return; fi
            kill -0 "$(cat "$d/pid" 2>/dev/null || echo $$)" 2>/dev/null || rm -rf "$d"
        done
        echo "ASK_WAIT $N: all configured cc slots are busy. An ask starts when one frees up." >&2
        sleep "${ASK_LOCK_POLL:-20}"
    done
}
ask() {
    local rc; [[ $1 == cc.* ]] && cc_wait
    [[ $1 == cc.* ]] || slot_take "${1%%.*}"
    send "$1"; rc=$?; slot_free
    [[ $1 == cc.* ]] && { rm -rf "$L"; trap - EXIT; }
    return $rc
}
send() { peerhub ask "${1%%.*}" -p "$1" --query-file "$Q" --stream "$N-$(date +%H%M%S)" --fresh --class plan --timeout-seconds "${ASK_LIMIT:-3600}" --writable -w "$O" \
  --add-dir "$W/cognia" --add-dir "$B" --add-dir "$W/_pkg/tools" --add-dir "$W/_pkg/plan" $(for d in ${ASK_DIRS:-}; do printf -- "--add-dir %s " "$d"; done) --final-only --response-out "$B/$N.$1.out.md" > "$B/$N.$1.log" 2>&1; }
ask "$P" && { echo "$N BY $P"; exit 0; }; echo "$N ${P}_FAIL -> $F"; ask "$F" && { echo "$N BY $F"; exit 0; }; echo "$N FAIL"; exit 1
