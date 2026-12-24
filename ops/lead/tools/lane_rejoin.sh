#!/usr/bin/env bash
# lane_rejoin.sh SUFFIX R LANE "scope note": a lane whose CI failed was fixed and committed by the lead: CI, R fresh reviews, merge.
# TITLE=... names the merge when the last commit is only the fix. Waits for a gap (no other CI or review), keeps the old CI logs under tmp/old. Result lines: go-SUFFIX.log and SUFFIX.merge.run.log.
{ P={{PACKAGE}}; T=$P/tools; B=$P/briefs; R={{REPOSITORY}}; s=$1 n=$2 lane=$3 note=$4; W=$R/.worktrees/$s
(( $# == 4 )) && [[ $n =~ ^[12]$ && -d $W ]] || { echo "usage: lane_rejoin.sh SUFFIX 1|2 LANE NOTE"; exit 2; }
[[ -z $(git -C "$W" status --porcelain) ]] || { echo "NOT_CLEAN $s"; exit 1; }
export LANE_FULL=${LANE_FULL:-0} WIP_MAX=${WIP_MAX:-99}
source "$T/merge_gate.sh" || exit 2
while ps -ef | grep -qE "[l]ane_(review|rereview|ci|reci)\.sh"; do echo "REJOIN_WAIT $s: active checks and reviews must finish before rejoining"; sleep 10; done
k=$(date +%m%d%H%M%S); for f in "$B/w8-$s.full."*.log; do [[ -e $f ]] && mv "$f" "$P/tmp/old/$(basename "$f" .log).$k.log"; done
[[ -f $B/$s.merge.run.log ]] && mv "$B/$s.merge.run.log" "$P/tmp/old/$s.merge.$k.log"  # an old WT_KEPT line would end wait_merged.sh at once
t0=$B/lane-go.$s.start; touch "$t0"
bash $T/lane_rereview.sh "$s" "rj$k" "$n" "$note" 2>&1 | tee -a "$B/w8-$s.run.log" | tail -n 3 | cut -c1-300
review_rc=${PIPESTATUS[0]}
(( review_rc == 0 )) || { echo "REVIEW_STOP $s exit=$review_rc: see $B/w8-$s.run.log and rerun"; exit 1; }
mg_fresh_gate "$s" "$t0" || { echo "$MG_LINE"; exit 1; }
sha=$(mg_short "$MG_SHA"); echo "MERGE_START $s $sha"
bash $T/merge_after.sh merge_lane "$s" "$lane $s: ${TITLE:-$(git -C "$W" log --no-merges -1 --format=%s)} (R=$MG_NEED approve on $sha); owner grant 2026-12-13 dev merge" 2>&1 | tee "$B/$s.merge.run.log"
exit "${PIPESTATUS[0]}"; }
