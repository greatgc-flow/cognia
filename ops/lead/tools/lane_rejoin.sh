#!/usr/bin/env bash
# lane_rejoin.sh SUFFIX R LANE "scope note": a lane whose CI failed was fixed and committed by the lead: CI, R fresh reviews, merge.
# TITLE=... names the merge when the last commit is only the fix. Waits for a gap (no other CI or review), keeps the old CI logs under tmp/old. Result lines: go-SUFFIX.log and SUFFIX.merge.run.log.
{ P=D:/Engram2/workspace/_pkg; T=$P/tools; B=$P/briefs; R=D:/Engram2/workspace/cognia; s=$1 n=$2 lane=$3 note=$4; W=$R/.worktrees/$s
(( $# == 4 )) && [[ $n =~ ^[12]$ && -d $W ]] || { echo "usage: lane_rejoin.sh SUFFIX 1|2 LANE NOTE"; exit 2; }
[[ -z $(git -C "$W" status --porcelain) ]] || { echo "NOT_CLEAN $s"; exit 1; }
export LANE_FULL=${LANE_FULL:-0} WIP_MAX=${WIP_MAX:-99} REV_PROFILES=${REV_PROFILES:-"cx.effort cc.standard"} REV_FALLBACK=${REV_FALLBACK:-cx.standard}
while ps -ef | grep -qE "[l]ane_(review|rereview|ci|reci)\.sh"; do sleep 10; done
k=$(date +%m%d%H%M%S); for f in "$B/w8-$s.full."*.log; do [[ -e $f ]] && mv "$f" "$P/tmp/old/$(basename "$f" .log).$k.log"; done
[[ -f $B/$s.merge.run.log ]] && mv "$B/$s.merge.run.log" "$P/tmp/old/$s.merge.$k.log"  # an old WT_KEPT line would end wait_merged.sh at once
t0=$B/lane-go.$s.start; touch "$t0"
bash $T/lane_rereview.sh "$s" "rj$k" "$n" "$note" 2>&1 | tee -a "$B/w8-$s.run.log" | tail -n 3 | cut -c1-300
ok=1; for ((i=1; i<=n; i++)); do f=$B/rev-$s.astra$i.out.md; grep -m1 -q "^VERDICT approve" "$f" 2>/dev/null && [[ $f -nt $t0 ]] || ok=0; done
((ok)) || { echo "NOT_APPROVED $s: $(grep -h -m1 '^VERDICT' $B/rev-$s.astra*.out.md 2>/dev/null | tr '\n' ' ')"; exit 1; }
sha=$(git -C "$W" rev-parse --short HEAD); echo "MERGE_START $s $sha"
bash $T/merge_after.sh merge_lane "$s" "$lane $s: ${TITLE:-$(git -C "$W" log --no-merges -1 --format=%s)} (R=$n approve on $sha); owner grant 2026-12-13 dev merge" > "$B/$s.merge.run.log" 2>&1; tail -n 2 "$B/$s.merge.run.log"
exit; }
