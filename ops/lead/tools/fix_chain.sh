#!/usr/bin/env bash
# fix_chain.sh suffix tag R testpath "commit msg" "rereview scope": lane_round; if it dies after the commit on Stale base/Dev changed, continue with lane_rereview.
T=D:/Engram2/workspace/_pkg/tools; R=D:/Engram2/workspace/cognia; S=$1; G=$2; N=$3; TP=$4; MSG=$5; SC=$6; W=$R/.worktrees/$S
out=$(bash $T/lane_round.sh "$S" "$G" "$N" "$TP" "$MSG" 2>&1); echo "$out" | tail -n 6
echo "$out" | grep -q "${S}_${G}_REVIEW_DONE" && exit 0
if [[ -z $(git -C $W status --porcelain) && $(git -C $W log -1 --format=%s) == "$MSG" ]]; then
  echo "RESUME_REREVIEW $S"; bash $T/lane_rereview.sh "$S" "$G" "$N" "$SC" 2>&1 | tail -n 5
else echo "CHAIN_FAIL $S"; exit 1; fi
