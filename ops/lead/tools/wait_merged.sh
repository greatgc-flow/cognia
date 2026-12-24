#!/usr/bin/env bash
# wait_merged.sh suffix... : return 0 once every lane is merged and pushed; 1 as soon as one lane keeps its worktree (merge failed).
# EARLY=1: a lane also counts while the merge train holds it (tmp/mergeq/candidate = the exact commit that becomes dev when its full suite passes).
# A candidate counts only while the train that wrote it is alive (tmp/mergeq/lock/pid). Reports pending lanes periodically, and whenever the list changes.
. "$(dirname -- "${BASH_SOURCE[0]}")/merge_gate.sh" || exit 2
{ B=${WM_BRIEFS:-$MG_B}; C=${WM_CANDIDATE:-$MG_Q/candidate}
train(){ mg_owner_alive "$(dirname -- "$C")/lock"; }
held(){ [[ -n ${EARLY:-} && -s $C ]] && grep -qE " $1( |$)" "$C" && train; }
byhand(){ git -C "$MG_R" log origin/dev -n 300 --merges --format=%s 2>/dev/null | grep -qiE "^merge: ([^ ]+ )?$1(:| )"; }  # merged by the lead without merge_lane.sh
said(){ grep -qE "^$1 $2( |$)" "$B/$2.merge.run.log" 2>/dev/null; }
for s in "$@"; do
  [[ $s =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "BAD_LANE $s: provide a valid lane suffix"; exit 2; }
done
# A lane with a living request is being worked on, however long its queue is; only one without a request runs into MERGE_WAIT_MAX.
told=; next=0; declare -A idle=()
while open=; late=; do  # every pass checks all lanes again: a held lane can still fail while another one is awaited
  for s in "$@"; do
    said MERGED_PUSHED "$s" || held "$s" && continue
    said WT_KEPT "$s" && { echo "NOT_MERGED $s: check $B/$s.merge.run.log, fix the refusal and queue again"; exit 1; }
    byhand "$s" && continue
    if [[ -f $MG_Q/$s.orphan ]]; then echo "NOT_MERGED $s: requester exited. See $MG_Q/$s.orphan and queue the lane again."; exit 1; fi
    open+=" $s"
    if [[ -z ${idle[$s]:-} ]] || mg_req_alive "$s"; then idle[$s]=$SECONDS; fi
    if (( SECONDS - idle[$s] >= MERGE_WAIT_MAX )); then late+=" $s"; fi
  done
  [[ -n $open ]] || break
  if [[ $late ]]; then echo "WAIT_TIMEOUT:$late had no result and no living merge request for $MERGE_WAIT_MAX s. Check the merge logs and queue the lanes again."; exit 1; fi
  if [[ $open != "$told" ]] || (( SECONDS >= next )); then echo "WAIT_MERGED waiting for:$open (ends when each has MERGED_PUSHED in $B/SUFFIX.merge.run.log or a merge on origin/dev; WT_KEPT ends it with NOT_MERGED)"; told=$open; next=$((SECONDS + MERGE_STATUS_INTERVAL)); fi
  sleep "${WM_POLL:-10}"
done
echo "ALL_MERGED $*"; exit; }
