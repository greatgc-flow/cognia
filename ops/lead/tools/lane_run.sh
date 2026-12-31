#!/usr/bin/env bash
{  # bash reads a running script piece by piece: the braces load it whole, so an edit cannot break a running lane
# lane_run.sh suffix WP testpaths "commit msg" [wait-file:marker ...] : wait markers -> wave p1/p2 -> green -> lane_ci -> R=2 review. Env WAVE_PEER/WAVE_PROFILE.
# LANE_RESUME=1 (lane_resume.sh): worktree and phase 1 exist, start at the host red run; with LANE_FROM=green phase 2 exists too, start at the host green run.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
T=$(dirname -- "$0"); S=$1; WP=$2; TP=$3; MSG=$4; shift 4; W=$R/.worktrees/$S; export WIP_MAX=${WIP_MAX:-6}
for w in "$@"; do until grep -q "${w##*:}" "${w%:*}" 2>/dev/null; do echo "MARKER_WAIT $S: waiting for ${w##*:} in ${w%:*}. Finish the prerequisite or correct the marker argument."; sleep 60; done; done
# Seats and quota stops from lane.conf (peer_route.sh), checked right before the first peer starts; a resume from green starts reviewers only.
seats="implement review"; if [[ -n ${LANE_RESUME:-} && ${LANE_FROM:-p2} == green ]]; then seats=review; fi
route_start $seats || exit 3
export WAVE_STREAM=${WAVE_STREAM:-w8-$S-${WAVE_PROFILE%%.*}}
if [[ -z ${LANE_RESUME:-} && $WAVE_PROFILE == cx.* && ${CX_ADMITTED:-} != "$S" ]]; then bash "$T/cx_admit.sh" "$S" || exit $?; fi  # 2026-12-21: stagger cx lane starts (lane.conf); cx implementers only
[[ -n ${LANE_RESUME:-} ]] || bash "$T/wave.sh" w8 dispatch $WP $S || { echo P1_FAIL; exit 1; }
src_snap() {
    local x
    printf 'HEAD %s\n' "$(git -C "$W" rev-parse --verify HEAD 2>/dev/null || true)"
    git -C "$W" status --porcelain=v1 --untracked-files=all -- "${owned_src[@]}"
    for x in "${owned_src[@]}"; do
        if [[ -f "$W/$x" && ! -L "$W/$x" ]]; then
            printf 'F %s %s\n' "$x" "$(git -C "$W" hash-object -- "$x")"
        elif [[ -L "$W/$x" ]]; then
            printf 'L %s %s\n' "$x" "$(readlink -- "$W/$x")"
        else
            printf 'M %s\n' "$x"
        fi
    done
}
owned_src=(); src_before=
if [[ -s $B/w8-$S.md ]]; then
    read_owned "$B/w8-$S.md"
    for x in "${owned[@]}"; do [[ $x == src/* ]] && owned_src+=("$x"); done
    (( ${#owned_src[@]} > 0 )) && src_before=$(src_snap)
fi
if [[ -z ${LANE_RESUME:-} || ${LANE_FROM:-p2} != green ]]; then
p1_red "$W" "$S" "$TP" || exit 1
base_landed "$W" || exit 1
bash "$T/wave.sh" w8 p2 $S || { echo P2_FAIL; exit 1; }
p2_line1=
IFS= read -r p2_line1 < "$B/w8-$S.p2.out.md" || true
p2_line1=${p2_line1%$'\r'}
if [[ $p2_line1 =~ ^STATUS:?[[:space:]]+blocked([[:space:]:.,].*)?$ ]]; then
    echo "PEER_BLOCKED ${p2_line1#STATUS }"
    exit 1
elif [[ ! $p2_line1 =~ ^STATUS:?[[:space:]]+done([[:space:]:.,].*)?$ ]]; then
    echo "WARN_MISSING_STATUS $S"
fi
if (( ${#owned_src[@]} > 0 )); then
    src_after=$(src_snap)
    if [[ $src_after == "$src_before" ]]; then
        echo "PEER_BLOCKED no src change under Owned paths"
        exit 1
    fi
fi
fi
green=(); for x in $TP; do green+=("$W/$x"); done
guards=$(guard_tests "$W" dev "${green[@]}")
[[ -z $guards ]] || mapfile -t -O "${#green[@]}" green <<< "$guards"
host_tests "$W" "$B/w8-$S.green.log" "${green[@]}" || { echo "GREEN_FAIL $(tail -n1 $B/w8-$S.green.log)"; exit 1; }
g=$(tail -n1 $B/w8-$S.green.log); echo "GREEN $g"
f=$(SYNC_TESTS=$TP bash "$T/lane_ci.sh" $S "$MSG") || { echo "$f"; exit 1; }; echo "$f"
bash "$T/lane_review.sh" $S ${REV_COUNT:-2} "Implementer $WAVE_PROFILE: red/green per $B/w8-$S.p2.out.md. Lead $TP: $g. NOT_RUN: live, pyright." || { echo "REVIEW_STOP $S: resolve the review failure above and rerun the review"; exit 1; }
echo "${S}_REVIEW_DONE"
exit; }
