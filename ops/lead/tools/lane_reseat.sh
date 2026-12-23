#!/usr/bin/env bash
# lane_reseat.sh suffix tag K R "WP title" "evidence" [WAIT_GLOB]: rerun review seat K (1|2) that did not start or gave no verdict,
# keep the other seat's approval on the same lane HEAD, then merge when all R seats approve.
# WAIT_GLOB: wait until no such file exists first (e.g. shard logs of a running suite; a loaded CPU fails the reviewer start).
T=D:/Engram2/workspace/_pkg/tools; B=D:/Engram2/workspace/_pkg/briefs; R=D:/Engram2/workspace/cognia
S=$1; G=$2; K=$3; N=$4; TITLE=$5; EV=$6; WG=${7:-}; W=$R/.worktrees/$S
[[ $K =~ ^[12]$ && $N =~ ^[12]$ && -d $W ]] || { echo "BAD_ARGS"; exit 2; }
while [[ -n $WG ]] && compgen -G "$WG" > /dev/null; do sleep 15; done
sha=$(git -C "$W" rev-parse HEAD); o=$((3-K)); other=$B/rev-$S.astra$o
if ((N == 2)); then
  [[ $(sed -n 2p "$other.out.md" 2>/dev/null | tr -d '\r') == "VERDICT approve" ]] && grep -q "$sha" "$other.md" || { echo "OTHER_SEAT_NOT_APPROVED $S"; exit 1; }
fi
hold=$B/rev-$S.reseat$G.$(date +%H%M%S)
for x in "$B/rev-$S.astra$K".* "$B/rev-$S.md"; do [[ -f $x ]] && mv "$x" "$hold.${x#"$B/rev-$S."}"; done
# lane_review always writes seat 1 when R=1: park the approved seat as seat 2.
if ((N == 2 && K == 2)); then for x in "$other".*; do mv "$x" "$B/rev-$S.astra2.${x#"$other".}"; done; fi
LANE_FULL=${LANE_FULL:-0} WIP_MAX=99 REV_ARCHIVE=$G REV_COUNT=1 bash "$T/lane_review.sh" "$S" 1 "$EV" 2>&1 | tail -n 4
for ((k=1; k<=N; k++)); do
  [[ $(sed -n 2p "$B/rev-$S.astra$k.out.md" 2>/dev/null | tr -d '\r') == "VERDICT approve" ]] || { echo "NOT_APPROVED $S seat$k"; echo "RESEAT_DONE $S $G"; exit 1; }
done
[[ $(git -C "$W" rev-parse HEAD) == "$sha" ]] || { echo "HEAD_MOVED $S"; echo "RESEAT_DONE $S $G"; exit 1; }
echo "MERGE_START $S ${sha:0:7}"
bash "$T/merge_after.sh" merge_lane "$S" "$TITLE ($G; R=$N approve on ${sha:0:7}); owner grant 2026-12-13 dev merge" > "$B/$S.merge.run.log" 2>&1; tail -n 3 "$B/$S.merge.run.log"
echo "RESEAT_DONE $S $G"
