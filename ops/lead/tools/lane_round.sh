#!/usr/bin/env bash
# lane_round.sh suffix tag R testpath "commit msg" runs a fix, CI and full or scoped review.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
(( $# == 5 )) || die "Expected suffix tag R testpath message"
T=$(dirname -- "$0"); S=$1; G=$2; N=$3; TP=$4; MSG=$5; W=$R/.worktrees/$S
valid "$S"; valid "$G"
# TP: one or more space-separated test paths (2026-12-22).
[[ $N =~ ^[12]$ && $TP =~ ^tests(/[a-zA-Z0-9_./-]+)?( tests(/[a-zA-Z0-9_./-]+)?)*$ && $TP != *..* ]] || die "Bad round"
read -ra targets <<< "$TP"
ownership
log=$B/$wave-$S.$G.green.log
unused "$log"

unset REV_BASE REV_PRIOR REV_ARCHIVE
# Keep errexit active inside the probe, including failures in snapshot().
prior=
if [[ -f $B/rev-$S.md ]]; then
    lane_lock
    set +e
    prior=$(set -e; snapshot; prior_reports "$B/rev-$S" "$tip")
    rc=$?
    set -e
    if (( rc )); then prior=; fi
    rmdir "$B/.lane-$S.lock"
    trap - EXIT
fi
bash "$T/lane_fix.sh" "$S" "$G" "src/**,tests/**,static/**"
echo "$G $(tail -n1 "$B/$wave-$S.$G.log")"
set -C
unset PYTEST_ADDOPTS
guards=$(guard_tests "$W" dev "${targets[@]}")
[[ -z $guards ]] || mapfile -t -O "${#targets[@]}" targets <<< "$guards"
host_tests "$W" "$log" "${targets[@]}" || { echo "GREEN_FAIL $(tail -n1 "$log")"; exit 1; }
g=$(tail -n1 "$log"); echo "GREEN $g"
head=$(git -C "$W" rev-parse --verify HEAD)
export REV_COUNT=$N
scope="Full review against dev."
note=
if [[ -n $prior && ${prior%% *} == "$head" ]]; then
    export REV_BASE=$head REV_PRIOR=$prior
    note=${REV_NOTE:-}
    scope="Scoped re-review: ONLY the $G delta $head..HEAD and closure of prior findings (prior reports appended); classify anything else as new, separately."
fi
f=$(bash "$T/lane_ci.sh" "$S" "$MSG") || { echo "$f"; exit 1; }; echo "$f"
lane_lock
for x in "$B/rev-$S.astra"* "$B/rev-$S.md"; do
    [[ -f $x ]] || continue
    y=$B/rev-$S.pre$G.${x#"$B/rev-$S."}
    unused "$y"
    mv "$x" "$y"
done
export REV_ARCHIVE=$G
rmdir "$B/.lane-$S.lock"
trap - EXIT
bash "$T/lane_review.sh" "$S" "$N" "$scope Lead $TP: $g. Lead ${f#FULL $S }. NOT_RUN: live, pyright.${note:+ $note}${REV_SCOPE_NOTE:+ $REV_SCOPE_NOTE}"
echo "${S}_${G}_REVIEW_DONE"
