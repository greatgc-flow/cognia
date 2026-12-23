#!/usr/bin/env bash
# wait_merged.sh suffix... : return 0 once every lane is merged and pushed; 1 as soon as one lane keeps its worktree (merge failed).
# EARLY=1: a lane also counts while the merge train holds it (tmp/mergeq/candidate = the exact commit that becomes dev when its full suite passes).
{ B=${WM_BRIEFS:-D:/Engram2/workspace/_pkg/briefs}; C=${WM_CANDIDATE:-D:/Engram2/workspace/_pkg/tmp/mergeq/candidate}
held(){ [[ -n ${EARLY:-} && -s $C ]] && grep -qE " $1( |$)" "$C"; }
byhand(){ git -C D:/Engram2/workspace/cognia log origin/dev -n 300 --merges --format=%s 2>/dev/null | grep -qiE "^merge: ([^ ]+ )?$1(:| )"; }  # merged by the lead without merge_lane.sh
said(){ grep -qE "^$1 $2( |$)" "$B/$2.merge.run.log" 2>/dev/null; }
while open=; do  # every pass checks all lanes again: a held lane can still fail while another one is awaited
  for s in "$@"; do
    said MERGED_PUSHED "$s" || held "$s" && continue
    said WT_KEPT "$s" && { echo "NOT_MERGED $s"; exit 1; }
    byhand "$s" && continue
    open=1
  done
  [[ -n $open ]] || break
  sleep "${WM_POLL:-10}"
done
echo "ALL_MERGED $*"; exit; }
