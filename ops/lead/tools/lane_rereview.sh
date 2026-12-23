#!/usr/bin/env bash
# lane_rereview.sh suffix tag R "scope text" : after lane_round died on "Dev changed": wait no merge, merge dev into lane, lane_reci, archive old reviews, lane_review.
source "$(dirname -- "$0")/peer_common.sh" || exit 2
T=$(dirname -- "$0"); S=$1; G=$2; N=$3; SC=$4; W=$R/.worktrees/$S
# dev moved without touching this lane's files (lane_base): the lane stays valid, so neither wait for merges nor merge dev.
tip=$(git -C "$W" rev-parse HEAD)
if ! git -C "$W" merge-base --is-ancestor "$(lane_base)" HEAD; then
  while ps -ef | grep -qE "[b]ash [A-Za-z]:/[^ ]*merge_lane\.sh"; do sleep 60; done
  git -C "$W" merge-base --is-ancestor dev HEAD || git -C "$W" merge -q --no-edit dev || { echo MERGE_FAIL; exit 1; }
fi
f=$(bash "$T/lane_reci.sh" "$S") || { echo "$f"; exit 1; }; echo "$f"
for x in "$B/rev-$S.astra"* "$B/rev-$S.md"; do [[ -f $x ]] && mv "$x" "$B/rev-$S.pre$G.${x#"$B/rev-$S."}"; done
export REV_COUNT=$N REV_ARCHIVE=$G
bash "$T/lane_review.sh" "$S" "$N" "$SC Lead ${f#FULL $S }. NOT_RUN: live, pyright."
echo "${S}_${G}_REVIEW_DONE"
