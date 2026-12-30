#!/usr/bin/env bash
# lane_review.sh suffix R(1|2) "evidence" runs fresh independent static reviews using REV_PROFILES and configured fallback.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
source "$(dirname -- "$0")/merge_gate.sh" || exit 2
(( $# == 3 )) || die "Expected suffix R evidence"
S=$1; N=$2; EV=$3
[[ $N =~ ^[12]$ ]] || die "Expected R=1 or R=2"
lane_lock
ownership
verified
bound=$record
mg_policy "$tip" || die "$MG_LINE"
if (( MG_MIN > N )) && [[ -z ${REV_RESEAT:-} ]]; then  # lane_reseat.sh reruns one seat; merge_gate.sh still counts all approvals
    echo "REVIEW_COUNT $S raised $N to $MG_MIN (classes=$MG_CLASSES_HIT)"
    N=$MG_MIN
fi
read -ra pr <<< "$REV_PROFILES"
(( N <= 2 && ${#pr[@]} >= N )) || die "REVIEW_SEATS $S needs $N distinct sessions. Configure enough reviewer seats and rerun."
complete=$B/rev-$S.astra.complete
unused "$complete"
brief=$B/rev-$S.md
bash "$(dirname -- "$0")/rev_brief.sh" "$S" "${IB##*/}" "$EV" "$N" >/dev/null || die "Brief failed"
[[ $(head -n "$(printf '%s\n' "$bound" | wc -l)" "$brief") == "$bound" ]] || die "Brief mismatch"
hash=$(digest "$brief")
request=$BASHPID-$RANDOM-$RANDOM
# 2026-12-23: read-only seats read a Git-free export of the lane tip (PeerHub docs/permissions.md). PeerHub fails an ask when
# anything in the shared .git changes, so a commit or merge in another lane used to kill running reviews.
V=$root/_pkg/tmp/rev/$S-$request
mkdir -p "$V" && git -C "$W" archive HEAD | tar -x -C "$V" || die "No review export"
set -C
for ((k=1; k<=N; k++)); do
    prefix=$B/rev-$S.astra$k
    unused "$prefix.md" "$prefix.out.md" "$prefix.log"
    rm -f "$prefix.by"
    streams[k]=rev-$S-astra$k-$request
    bindings[k]="REVIEW ${streams[k]} $hash"
    {
        echo "${bindings[k]}"
        echo "Copy the REVIEW line immediately above this instruction to line 1 of your reply. Put VERDICT: approve or VERDICT: changes on line 2 and SCORE: n/100 on line 3. Pass requires $REVIEW_PASS/100. $(base_rules_line "ops/lead/workspace/AGENTS.md in the review folder")"  # merge_gate.sh hashes the brief from line 3 on
        cat "$brief"
    } > "$prefix.md"
    queries[k]=$(digest "$prefix.md")
done
# seat PROFILE PREFIX STREAM K: ag read-only mode is blocked (peerhub#1218), so an ag seat may write, but only in an export of its own; never on the lane.
seat() {
    local v=$V mode=()
    if [[ $1 == ag.* ]]; then
        v=$V.ag$4; mode=(--class plan --writable)
        mkdir "$v" && git -C "$W" archive "$tip" | tar -x -C "$v" || return 76
    fi
    ask "$2" "${1%%.*}" -p "$1" --query-file "$2.md" --stream "$3" --fresh "${mode[@]}" -w "$v" || return $?
    echo "$1" >| "$2.by"
}
for ((k=1; k<=N; k++)); do
    prefix=$B/rev-$S.astra$k
    # Set REV_PROFILES per wave. A non-cx seat falls back once, to a profile that no seat of this round has.
    p=${pr[k-1]}
    { rc=0; seat "$p" "$prefix" "${streams[k]}" "$k" || rc=$?
      if (( rc != 0 )); then
        [[ $p != cx.* ]] && (( rc != 2 && rc != 75 && rc != 76 )) || exit "$rc"
        fb=$(route_select review_fallback "$REV_FALLBACK" "${pr[@]:0:N}" ${REV_NOT:-}) || exit "$rc"
        echo "REVIEW_FALLBACK $S astra$k: $p failed (exit $rc) -> $fb"
        mv "$prefix.log" "$prefix.$p.fail.log"; rm -f "$prefix.out.md"
        seat "$fb" "$prefix" "${streams[k]}-fb" "$k.fb" || exit $?
      fi; } &
    pids[k]=$!
done
failed=0; used=" ${REV_NOT:-} "  # REV_NOT: the profile of the seat that lane_reseat.sh keeps
for ((k=1; k<=N; k++)); do
    rc=0
    wait "${pids[k]}" || rc=$?
    by=$(cat "$B/rev-$S.astra$k.by" 2> /dev/null) || by=
    echo "astra$k ${by:-no reviewer} exit=$rc"
    if (( rc == 0 )) && [[ -z $by || $used == *" $by "* ]]; then echo "REVIEW_TWICE $S: ${by:-an unknown profile} cannot fill two seats"; rc=1; fi
    used+="$by "
    out=$B/rev-$S.astra$k.out.md
    v=$(mg_verdict "$out" "${bindings[k]}")
    if (( rc != 0 )) || [[ $v != approve ]]; then
        echo "REVIEW_SEAT $S astra$k $v (exit $rc). Check $out and rerun the seat with a verdict and a score of at least $REVIEW_PASS/100."
        failed=1
    fi
done
for v in "$V" "$V".ag*; do
    [[ ! -d $v ]] || python -c "import shutil,sys,os,stat; shutil.rmtree(sys.argv[1], onexc=lambda f,p,e: (os.chmod(p, stat.S_IWRITE), f(p)))" "$v" 2>/dev/null ||
        echo "REVIEW_CLEANUP_PENDING $S: look at $v and delete it"
done
(( !failed )) || die "REVIEW_STOP $S: resolve the seat results above and start a new review round"
for ((k=1; k<=N; k++)); do
    [[ $(digest "$B/rev-$S.astra$k.md") == "${queries[k]}" ]] || die "Query changed"
done
verified
[[ $record == "$bound" && $(digest "$brief") == "$hash" ]] || die "Review changed"
check_dev
for ((k=1; k<=N; k++)); do echo "== rev-$S.astra$k.out.md: VERDICT: approve"; done
printf '%s\n' "$hash" > "$complete.new" && mv -f "$complete.new" "$complete"
