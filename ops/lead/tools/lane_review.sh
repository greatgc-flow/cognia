#!/usr/bin/env bash
# lane_review.sh suffix R(1|2) "evidence" runs fresh independent static reviews using REV_PROFILES and configured fallback.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
(( $# == 3 )) || die "Expected suffix R evidence"
S=$1; N=$2; EV=$3
[[ $N =~ ^[12]$ ]] || die "Expected R=1 or R=2"
lane_lock
ownership
verified
bound=$record
brief=$B/rev-$S.md
bash "$(dirname -- "$0")/rev_brief.sh" "$S" "${IB##*/}" "$EV" "$N" >/dev/null || die "Brief failed"
[[ $(head -n "$(printf '%s\n' "$bound" | wc -l)" "$brief") == "$bound" ]] || die "Brief mismatch"
hash=$(digest "$brief")
request=$BASHPID-$RANDOM-$RANDOM
# 2026-12-23: read-only seats read a Git-free export of the lane tip (PeerHub docs/permissions.md). PeerHub fails an ask when
# anything in the shared .git changes, so a commit or merge in another lane used to kill running reviews.
V=D:/Engram2/workspace/_pkg/tmp/rev/$S-$request
mkdir -p "$V" && git -C "$W" archive HEAD | tar -x -C "$V" || die "No review export"
set -C
for ((k=1; k<=N; k++)); do
    prefix=$B/rev-$S.astra$k
    unused "$prefix.md" "$prefix.out.md" "$prefix.log"
    streams[k]=rev-$S-astra$k-$request
    bindings[k]="REVIEW ${streams[k]} $hash"
    {
        echo "${bindings[k]}"
        echo "Copy the first line exactly as reply line 1. Line 2 must be exactly VERDICT approve or VERDICT changes. No other verdicts."
        cat "$brief"
    } > "$prefix.md"
    queries[k]=$(digest "$prefix.md")
done
# lane.conf (2026-12-21): REV_PROFILES_CC_REST replaces REV_PROFILES when no cc seat is set (cc rest), e.g. "cx.effort ag.deepthink" to move one seat off cx.
[[ -f $(dirname -- "$0")/lane.conf ]] && source "$(dirname -- "$0")/lane.conf"
[[ -n ${REV_PROFILES_CC_REST:-} && " ${REV_PROFILES:-} " != *" cc."* ]] && REV_PROFILES=$REV_PROFILES_CC_REST
# ag seat: ag read-only mode is blocked (peerhub#1218), so ag reviews run writable on the worktree; any HEAD/status change fails the seat (restored) and falls back to cx.
ag_seat() { local prefix=$1 p=$2 st=$3 h0 rc=0
    h0=$(git -C "$W" rev-parse HEAD; git -C "$W" status --porcelain)
    ask "$prefix" ag -p "$p" --query-file "$prefix.md" --stream "$st" --fresh --class plan --writable -w "$W" || rc=$?
    if [[ $(git -C "$W" rev-parse HEAD; git -C "$W" status --porcelain) != "$h0" ]]; then
        echo "AG_SEAT_TOUCHED_WORKTREE" >> "$prefix.log"; rc=1
        [[ $(printf '%s\n' "$h0" | wc -l) == 1 ]] && git -C "$W" reset -q --hard "$h0" && git -C "$W" clean -fdq
    fi; return $rc; }
for ((k=1; k<=N; k++)); do
    prefix=$B/rev-$S.astra$k
    # Set REV_PROFILES per wave. Non-cx seats fall back once to REV_FALLBACK.
    pr=(${REV_PROFILES:-${REV_PROFILE:-cx.effort cc.effort}}); p=${pr[(k-1)%${#pr[@]}]}
    { if [[ $p == ag.* ]]; then ag_seat "$prefix" "$p" "${streams[k]}"; else ask "$prefix" "${p%%.*}" -p "$p" --query-file "$prefix.md" --stream "${streams[k]}" --fresh -w "$V"; fi || {
        rc=$?; [[ $p == cx.* ]] && exit $rc
        mv "$prefix.log" "$prefix.$p.fail.log"; rm -f "$prefix.out.md"
        fb=${REV_FALLBACK:-cx.effort}; ask "$prefix" "${fb%%.*}" -p "$fb" --query-file "$prefix.md" --stream "${streams[k]}-fb" --fresh -w "$V"; }; } &
    pids[k]=$!
done
failed=0
for ((k=1; k<=N; k++)); do
    rc=0
    wait "${pids[k]}" || rc=$?
    echo "astra$k exit=$rc"
    out=$B/rev-$S.astra$k.out.md
    if (( rc != 0 )) || ! awk -v id="${bindings[k]}" '
        { sub(/\r$/, "") }
        NR == 1 && $0 != id { exit 1 }
        NR == 2 && $0 != "VERDICT approve" { exit 1 }
        NR > 2 && toupper($0) ~ /^[^A-Z]*VERDICT (APPROVE|CHANGES)|^REVIEW REV-/ { exit 1 }
        END { if (NR < 2) exit 1 }
    ' "$out"; then
        failed=1
    fi
done
python -c "import shutil,sys,os,stat; shutil.rmtree(sys.argv[1], onexc=lambda f,p,e: (os.chmod(p, stat.S_IWRITE), f(p)))" "$V" 2>/dev/null || true
(( !failed )) || die "Incomplete or negative review"
for ((k=1; k<=N; k++)); do
    [[ $(digest "$B/rev-$S.astra$k.md") == "${queries[k]}" ]] || die "Query changed"
done
verified
[[ $record == "$bound" && $(digest "$brief") == "$hash" ]] || die "Review changed"
check_dev
for ((k=1; k<=N; k++)); do echo "== rev-$S.astra$k.out.md: VERDICT approve"; done
