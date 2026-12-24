#!/usr/bin/env bash
# lane_complete.sh suffix tag R "WP title" "commit msg" "review evidence": finish a round whose peer left a partial fix.
# Precondition: the lead has completed the edits in the lane worktree (uncommitted) and no chain runs on the lane.
# Steps: lane_ci (commit + focused CI), archive the old reviews, full review by R fresh seats, merge when all approve.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
T=$MG_T; B=$MG_B; R=$MG_R
(( $# == 6 )) || { echo "BAD_ARGS"; exit 2; }
S=$1; G=$2; N=$3; TITLE=$4; MSG=$5; EV=$6; W=$R/.worktrees/$S
[[ $N =~ ^[12]$ && -n $(git -C "$W" status --porcelain) ]] || { echo "NOTHING_TO_COMMIT $S"; exit 2; }
export WIP_MAX=99 LANE_FULL=${LANE_FULL:-0} REV_COUNT=$N REV_ARCHIVE=$G
f=$(bash "$T/lane_ci.sh" "$S" "$MSG" 2>&1) || { echo "CI_FAIL $f"; echo "COMPLETE_DONE $S $G"; exit 1; }; echo "$f"
sha=$(git -C "$W" rev-parse HEAD)
for x in "$B/rev-$S.astra"* "$B/rev-$S.md"; do
  [[ -f $x ]] || continue
  y=$B/rev-$S.pre$G.${x#"$B/rev-$S."}; [[ ! -e $y ]] || { echo "ARCHIVE_EXISTS $y"; exit 1; }
  mv "$x" "$y"
done
bash "$T/lane_review.sh" "$S" "$N" "Full review against dev. $EV Lead ${f#FULL $S }. NOT_RUN: live, pyright." 2>&1 | tail -n 4
for ((k=1; k<=N; k++)); do
  q=$B/rev-$S.astra$k; v=none
  [[ ! -f $q.md ]] || v=$(mg_verdict "$q.out.md" "$(head -n 1 "$q.md" | tr -d '\r')")
  [[ $v == approve ]] || { echo "NOT_APPROVED $S seat$k $v"; echo "COMPLETE_DONE $S $G"; exit 1; }
done
[[ $(git -C "$W" rev-parse HEAD) == "$sha" ]] || { echo "HEAD_MOVED $S"; echo "COMPLETE_DONE $S $G"; exit 1; }
echo "MERGE_START $S ${sha:0:7}"
bash "$T/merge_after.sh" merge_lane "$S" "$TITLE ($G; R=$N approve on ${sha:0:7}); owner grant 2026-12-13 dev merge" > "$B/$S.merge.run.log" 2>&1; tail -n 3 "$B/$S.merge.run.log"
echo "COMPLETE_DONE $S $G"
